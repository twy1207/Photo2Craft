from datetime import datetime, timezone
import json
from pathlib import Path
from struct import pack
import sys
from types import SimpleNamespace

from PIL import Image
import pytest

from photo2craft import cli, trellis


@pytest.mark.parametrize("failure, reason", [
    (None, None),
    ("api", "공식 TRELLIS.2 API에서 /preprocess_image와 /generate_glb를 확인하지 못했습니다"),
    ("preprocess", "전처리 단계에서 실패했습니다"),
    ("duration", "요청 360초 · 무료 일일 할당량 300초"),
    ("quota_oversize", "요청 360초 · 무료 일일 할당량 300초"),
    ("quota_retry_success", None),
    ("quota_retry_failure", "ZeroGPU 잔량 부족"),
    ("quota_retry_duration", "요청 360초 · 무료 일일 할당량 300초"),
    ("quota_no_backup", "ZeroGPU 잔량 부족"),
    ("timeout", "ZeroGPU 실행 시간 초과"),
    ("invalid_glb", "완전한 GLB 파일을 받지 못했습니다"),
])
def test_generate_mesh_retries_only_account_quota_at_512(tmp_path, monkeypatch, capsys, failure, reason):
    photo = tmp_path / "input.png"
    Image.new("RGB", (2, 2)).save(photo)
    output = tmp_path / "result"
    config = tmp_path / "tokens.json"
    config.write_text('{"tokens": ["first", "second", "duplicate", "third", "fourth"]}', encoding="utf-8")
    jobs, quota_requests = [], []
    retry = failure in {"quota_retry_success", "quota_retry_failure", "quota_retry_duration"}
    model_json = b'{"asset":{"version":"2.0"},"meshes":[{"primitives":[{}]}]}'
    model_json += b" " * (-len(model_json) % 4)
    glb = pack("<4sIII4s", b"glTF", 2, 20 + len(model_json), len(model_json), b"JSON") + model_json

    class FakeHub:
        def __init__(self, *, endpoint):
            assert endpoint == "https://huggingface.co"

        def get_zero_gpu_quota(self, *, token):
            quota_requests.append(token)
            remaining = {"token-1": 239, "token-2": 240, "token-3": 280, "token-4": 300}[token]
            if failure == "quota_no_backup" and token in {"token-3", "token-4"}:
                remaining = 239
            return SimpleNamespace(base=300, remaining=remaining, resets_at=None, overquota_used=None)

    class FakeSpace:
        def __init__(self, url, *, token, download_files, **_):
            assert url == trellis.SPACE_URL
            assert token in ({"token-2", "token-3"} if retry else {"token-2"})
            self.token = token
            self.downloads = download_files

        def view_api(self, **_):
            endpoints = ["/preprocess_image", "/generate_glb"]
            if failure == "api":
                endpoints = ["/preprocess_image", "/image_to_3d", "/extract_glb"]
            return {"named_endpoints": dict.fromkeys(endpoints)}

        def close(self):
            assert self.downloads.is_dir()

        def predict(self, *args, api_name):
            jobs.append((self.token, api_name))
            if api_name == "/preprocess_image":
                assert args == (str(photo),)
                if failure == "preprocess":
                    raise RuntimeError("You have exceeded your ZeroGPU runs limit.")
                prepared = self.downloads / "image.png"
                Image.new("RGB", (1, 1), "red").save(prepared)
                return str(prepared)
            assert api_name == "/generate_glb"
            prepared = self.downloads.parent / "result" / "prepared.png"
            assert args == (str(prepared), 0, "512", *trellis.SAMPLER, 100_000, 1024)
            assert prepared.read_bytes() == (self.downloads / "image.png").read_bytes()
            if failure == "duration":
                raise RuntimeError("The requested GPU duration (360s) is larger than the maximum allowed. token-2")
            if failure == "quota_oversize":
                raise RuntimeError("You have exceeded your GPU quota (300s left vs. 360s requested)")
            if retry or failure == "quota_no_backup":
                if self.token == "token-2":
                    raise RuntimeError("You have exceeded your free ZeroGPU quota (240s requested vs. 90s left)")
                if failure == "quota_retry_failure":
                    raise RuntimeError("You have exceeded your GPU quota (5.5s left vs. 240s requested)")
                if failure == "quota_retry_duration":
                    raise RuntimeError("The requested GPU duration (360s) is larger than the maximum allowed.")
            if failure == "timeout":
                raise RuntimeError("GPU task timed out")
            asset = self.downloads / "asset.glb"
            asset.write_bytes(b"incomplete" if failure == "invalid_glb" else glb)
            return str(asset)

    monkeypatch.setitem(sys.modules, "gradio_client", SimpleNamespace(Client=FakeSpace, handle_file=lambda path: path))
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=FakeHub))
    monkeypatch.setitem(sys.modules, "huggingface_hub.utils", SimpleNamespace(
        get_stored_tokens=lambda: {
            "first": "token-1", "second": "token-2", "duplicate": "token-2",
            "third": "token-3", "fourth": "token-4",
        },
    ))

    if reason:
        if retry:
            monkeypatch.setattr(sys, "argv", [
                "photo2craft", "generate-mesh", str(photo), "--out", str(output), "--token-config", str(config),
            ])
            with pytest.raises(SystemExit) as exit_status:
                cli.main()
            assert exit_status.value.code == 1
            report = capsys.readouterr().err
            assert "second (요청 전 잔량 240초)" in report
            assert "third (요청 전 잔량 280초)" in report
            assert "서버 응답 잔량 90초" in report
        else:
            with pytest.raises(ValueError, match=reason) as error:
                trellis.generate_mesh(photo, output, config)
            report = str(error.value)
        assert reason in report
        assert str(output) in report
        assert all(token not in report for token in ("token-2", "token-3"))
        if failure == "quota_retry_failure":
            assert "서버 응답 잔량 5.5초" in report
    else:
        trellis.generate_mesh(photo, output, config)

    manifest = json.loads((output / "generation.json").read_text(encoding="utf-8"))
    assert manifest["request"]["resolution"] == "512"
    assert manifest["request"]["seed"] == 0
    assert manifest["quota_remaining_seconds"] == {"before_generation": 280 if retry else 240}
    assert [attempt["account"] for attempt in manifest["attempts"]] == (["second", "third"] if retry else ["second"])
    assert "token-2" not in str(manifest) and "token-3" not in str(manifest)
    if retry:
        assert "서버 응답 잔량 90초" in manifest["attempts"][0]["error"]
    if failure == "quota_no_backup":
        assert "재시도할 수 있는 무료 ZeroGPU 계정이 없습니다" in capsys.readouterr().out

    if failure not in {"api", "preprocess"}:
        assert manifest["prepared_image"] == "prepared.png"
        with Image.open(output / "prepared.png") as prepared:
            assert prepared.size == (1, 1)
    else:
        assert manifest["prepared_image"] is None
        assert not (output / "prepared.png").exists()

    if reason:
        assert reason in manifest["error"]
        assert manifest["model"] is None
        assert not (output / "model.glb").exists()
        with pytest.raises(ValueError, match="실패 기록"):
            trellis.generate_mesh(photo, output, config)
    else:
        assert manifest["error"] is None
        assert manifest["model"] == "model.glb"
        assert (output / "model.glb").read_bytes() == glb
        trellis.generate_mesh(photo, output, config)

    expected_jobs = []
    if failure != "api":
        expected_jobs.append(("token-2", "/preprocess_image"))
    if failure not in {"api", "preprocess"}:
        expected_jobs.append(("token-2", "/generate_glb"))
    if retry:
        expected_jobs.append(("token-3", "/generate_glb"))
    assert jobs == expected_jobs
    expected_quota_requests = ["token-1", "token-2"]
    if retry or failure == "quota_no_backup":
        expected_quota_requests.append("token-3")
    if failure == "quota_no_backup":
        expected_quota_requests.append("token-4")
    assert quota_requests == expected_quota_requests


def test_no_free_token_has_enough_quota(capsys):
    def get_quota(*, token):
        day = {"a": 28, "b": 27, "c": 29, "paid": 26}[token]
        return SimpleNamespace(
            base=2400 if token == "paid" else 300,
            remaining=2400 if token == "paid" else 239,
            overquota_used=None,
            resets_at=datetime(2026, 11, day, tzinfo=timezone.utc),
        )

    with pytest.raises(ValueError, match="2026-11-27 09:00 KST"):
        next(trellis.available_free_tokens(
            {"a": "a", "b": "b", "c": "c", "paid": "paid"},
            SimpleNamespace(get_zero_gpu_quota=get_quota),
        ))
    notices = capsys.readouterr().out
    assert notices.count("건너뜁니다") == 3
    assert "무료 계정으로 확인되지 않았습니다" in notices


def test_generate_mesh_rejects_other_resolution_before_reading_input():
    with pytest.raises(ValueError, match="512로 고정"):
        trellis.generate_mesh(Path("missing.png"), Path("unused"), resolution="1024")
