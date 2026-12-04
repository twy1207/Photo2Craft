"""Generate a GLB using the official TRELLIS.2 Space."""
from contextlib import closing
from datetime import timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import copyfile
from struct import unpack
from tempfile import TemporaryDirectory

from PIL import Image

from .trellis_auth import HUB_URL, load_tokens

SPACE_ID = "microsoft/TRELLIS.2"
SPACE_URL = "https://microsoft-trellis-2.hf.space"
FREE_GPU_SECONDS = 300
START_GPU_SECONDS = 240
RESOLUTION = "512"
SEED = 0
SAMPLER = (
    7.5, 0.7, 12, 5.0,  # Sparse structure
    7.5, 0.5, 12, 3.0,  # Shape
    1.0, 0.0, 12, 3.0,  # Material
)
DECIMATION_TARGET = 100_000
TEXTURE_SIZE = 1024
PREPROCESS_ENDPOINT = "/preprocess_image"
GENERATE_ENDPOINT = "/generate_glb"


class AccountQuotaRejected(ValueError):
    """The generation request was rejected for this account's remaining GPU time."""


def verify_glb(path):
    with path.open("rb") as model:
        header = model.read(20)
        if len(header) != 20:
            raise ValueError("완전한 GLB 파일을 받지 못했습니다.")
        magic, version, size, json_size, chunk = unpack("<4sIII4s", header)
        if (magic, version, chunk) != (b"glTF", 2, b"JSON") or (
            size != path.stat().st_size or not 0 < json_size <= size - 20
        ):
            raise ValueError("GLB 파일의 형식이나 크기가 올바르지 않습니다.")
        try:
            document = json.loads(model.read(json_size))
        except (UnicodeError, ValueError):
            raise ValueError("GLB 형상 정보를 읽지 못했습니다.") from None
        if not isinstance(document, dict) or not document.get("meshes"):
            raise ValueError("GLB에 메시가 없습니다.")


def read_quota(api, token, name):
    try:
        return api.get_zero_gpu_quota(token=token)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        reason = {
            401: "토큰이 만료되었거나 유효하지 않습니다.",
            403: "ZeroGPU 잔량 조회 권한을 확인해 주세요.",
            429: "잔량 조회 요청이 제한됐습니다.",
        }.get(status, f"ZeroGPU 잔량을 읽지 못했습니다 ({type(exc).__name__}).")
        print(f"{name} - {reason}", flush=True)
        return None


def available_free_tokens(tokens, api):
    resets = []
    checked_tokens = set()
    found = False
    for name, token in tokens.items():
        if not token:
            print(f"{name} - 저장소에 계정 토큰이 없습니다.", flush=True)
            continue
        if token in checked_tokens:
            continue
        checked_tokens.add(token)
        quota = read_quota(api, token, name)
        if quota is None:
            continue
        if quota.base != FREE_GPU_SECONDS or quota.overquota_used not in (0, None):
            print(f"{name} - ZeroGPU 무료 계정으로 확인되지 않았습니다.", flush=True)
            continue
        if quota.resets_at is not None:
            resets.append(quota.resets_at)
        if quota.remaining < START_GPU_SECONDS:
            print(f"{name} - {int(quota.remaining)}초 남아 건너뜁니다.", flush=True)
            continue
        found = True
        yield name, token, quota.remaining
    if found:
        return
    hint = ""
    if resets:
        kst = timezone(timedelta(hours=9))
        hint = f" 확인된 GPU 시간 할당량의 가장 이른 리셋은 {min(resets).astimezone(kst):%Y-%m-%d %H:%M KST}입니다."
    raise ValueError(f"지금 사용할 수 있는 무료 ZeroGPU 계정이 없습니다.{hint}")


def checked_call(stage, function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except Exception as exc:
        message = str(exc).casefold()
        duration_limit = re.search(
            r"requested gpu duration \((\d+)s\) is larger than the maximum allowed", message,
        )
        quota_rejected = "you have exceeded your" in message and "gpu quota" in message
        requested = re.search(r"(\d+(?:\.\d+)?)s\s+requested\b", message) if quota_rejected else None
        duration = duration_limit or requested
        requested_seconds = float(duration[1]) if duration else None
        error_type = ValueError
        if requested_seconds is not None and requested_seconds > FREE_GPU_SECONDS:
            reason = f"ZeroGPU 허용 한도 초과 (요청 {requested_seconds:g}초 · 무료 일일 할당량 {FREE_GPU_SECONDS}초)"
        elif duration_limit:
            reason = f"ZeroGPU 허용 한도 초과 (요청 {requested_seconds:g}초)"
        elif "zerogpu runs limit" in message:
            reason = "ZeroGPU 실행 횟수 한도"
        elif quota_rejected:
            reason = "ZeroGPU 잔량 부족"
            remaining = re.search(r"(\d+(?:\.\d+)?)s\s+left\b", message)
            if requested and remaining:
                reason += f" (요청 {requested[1]}초 · 서버 응답 잔량 {remaining[1]}초)"
            if stage == "GLB 생성":
                error_type = AccountQuotaRejected
        elif "gpu task timeout" in message or "gpu task timed out" in message:
            reason = "ZeroGPU 실행 시간 초과"
        elif "not enabled verbose error reporting" in message:
            reason = "Space가 세부 오류를 제공하지 않음"
        else:
            reason = type(exc).__name__
        raise error_type(f"TRELLIS.2 {stage} 단계에서 실패했습니다. {reason}") from None


def run_space(photo, stage, token, client_type, handle_file):
    downloads = stage.parent / "downloads"
    downloads.mkdir(exist_ok=True)
    client = checked_call(
        "연결", client_type, SPACE_URL, token=token, verbose=False, analytics_enabled=False,
        download_files=downloads, max_workers=1,
    )
    with closing(client):
        schema = checked_call("API 확인", client.view_api, print_info=False, return_format="dict")
        endpoints = schema.get("named_endpoints", {})
        if PREPROCESS_ENDPOINT not in endpoints or GENERATE_ENDPOINT not in endpoints:
            raise ValueError("공식 TRELLIS.2 API에서 /preprocess_image와 /generate_glb를 확인하지 못했습니다.")

        prepared = stage / "prepared.png"
        if not prepared.is_file():
            print("사진 전처리 중", flush=True)
            result = checked_call(
                "전처리", client.predict, handle_file(str(photo)), api_name=PREPROCESS_ENDPOINT,
            )
            copyfile(downloaded_file(result, downloads), prepared)

        print(f"해상도 {RESOLUTION}로 GLB 생성 중", flush=True)
        result = checked_call(
            "GLB 생성", client.predict, handle_file(str(prepared)), SEED, RESOLUTION,
            *SAMPLER, DECIMATION_TARGET, TEXTURE_SIZE, api_name=GENERATE_ENDPOINT,
        )
        if isinstance(result, (tuple, list)) and result:
            result = result[0]
        model = downloaded_file(result, downloads)
        verify_glb(model)
        copyfile(model, stage / "model.glb")


def downloaded_file(result, downloads):
    if isinstance(result, (str, Path)):
        path = Path(result).resolve()
        if path.is_relative_to(downloads) and path.is_file():
            return path
    raise ValueError("TRELLIS.2 응답에서 내려받은 파일을 찾지 못했습니다.")


def generate_mesh(photo: Path, out: Path, config: Path | None = None, *, resolution: str = RESOLUTION):
    if resolution != RESOLUTION:
        raise ValueError(f"GLB 생성 해상도는 {RESOLUTION}로 고정되어 있습니다.")
    photo, out = photo.resolve(), out.resolve()
    with Image.open(photo) as image:
        image.verify()
    request = {
        "space": SPACE_ID,
        "photo_sha256": sha256(photo.read_bytes()).hexdigest(),
        "resolution": resolution,
        "seed": SEED,
        "sampler": list(SAMPLER),
        "decimation_target": DECIMATION_TARGET,
        "texture_size": TEXTURE_SIZE,
    }
    if out.exists():
        manifest = out / "generation.json"
        cached = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else None
        if not isinstance(cached, dict) or cached.get("request") != request:
            raise ValueError("출력 폴더를 사용 중입니다. 새 --out 경로를 지정해 주세요.")
        if cached.get("model") is None:
            raise ValueError("이 폴더에는 실패 기록이 있습니다. 다시 생성하려면 새 --out 경로를 사용하세요.")
        verify_glb(out / "model.glb")
        print(f"저장된 GLB 재사용 - {out}", flush=True)
        return

    try:
        from gradio_client import Client, handle_file
        from huggingface_hub import HfApi
    except ImportError:
        raise ValueError('TRELLIS.2 선택 의존성을 설치해 주세요 (pip install -e ".[trellis]").') from None
    tokens = load_tokens(config)
    if not any(tokens.values()):
        raise ValueError("저장된 토큰이 없습니다. trellis-auth로 토큰을 등록해 주세요.")

    accounts = available_free_tokens(tokens, HfApi(endpoint=HUB_URL))
    account = next(accounts)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".trellis-", dir=out.parent) as temporary:
        stage = Path(temporary) / "result"
        stage.mkdir()
        attempts = []
        for attempt_number in (1, 2):
            name, token, before = account
            print(f"{name} - GPU {before:g}초 남아 생성을 시작합니다.", flush=True)
            attempt = {"account": name, "quota_before_seconds": before, "error": None}
            attempts.append(attempt)
            try:
                run_space(photo, stage, token, Client, handle_file)
            except ValueError as exc:
                attempt["error"] = str(exc)
                if isinstance(exc, AccountQuotaRejected) and attempt_number == 1:
                    print("ZeroGPU 잔량 부족으로 다음 무료 계정을 확인합니다.", flush=True)
                    account = next(accounts, None)
                    if account is not None:
                        continue
                    print("재시도할 수 있는 무료 ZeroGPU 계정이 없습니다.", flush=True)
            break

        error = None
        if attempts[-1]["error"] is not None:
            error = "\n".join(
                f"{item['account']} (요청 전 잔량 {item['quota_before_seconds']:g}초) - {item['error']}"
                for item in attempts
            )
        prepared = "prepared.png" if (stage / "prepared.png").is_file() else None
        result = {
            "request": request,
            "prepared_image": prepared,
            "model": "model.glb" if error is None else None,
            "error": error,
            "quota_remaining_seconds": {"before_generation": before},
            "attempts": attempts,
        }
        if error is None:
            preview = stage.parent / "preview"
            try:
                from .clay import render_local_views
                from .mesh import load_geometry

                vertices, faces = load_geometry(stage / "model.glb")
                views = render_local_views(vertices, faces, preview)
                preview.rename(stage / "preview")
                result["local_preview"] = [f"preview/{path.name}" for path in views.values()]
            except ImportError:
                result["local_preview_error"] = 'pip install -e ".[mesh]" 설치가 필요합니다.'
            except (OSError, ValueError) as exc:
                result["local_preview_error"] = f"미리보기를 만들지 못했습니다 ({type(exc).__name__})."
        (stage / "generation.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        stage.rename(out)
    if error is not None:
        saved = "전처리 이미지와 실행 기록" if prepared else "실행 기록"
        raise ValueError(f"{error}\n{saved}을 {out}에 저장했습니다.")
    print(f"GLB 저장 - {out / 'model.glb'}", flush=True)
    if "local_preview" in result:
        print(f"로컬 미리보기 8장 - {out / 'preview'}", flush=True)
    else:
        print(f"로컬 미리보기 - {result['local_preview_error']}", flush=True)
