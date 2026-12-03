# Photo2Craft

건물 사진의 비율과 특징을 Minecraft 블록 건축물로 옮기는 프로젝트다.

- **웹 데모**에서는 동봉된 고딕 GLB 결과를 사진 및 Clay와 비교할 수 있다. 블록을 편집하고 Java 데이터팩을 내려받을 수 있다.
- **사진 생성 CLI**는 공식 TRELLIS.2 Space에 해상도 512로 GLB 생성을 요청한다.
- **GLB 변환 CLI**는 메시를 블록으로 옮기고 Clay 윤곽과 GLB의 넓은 표면을 기준으로 다듬는다. 웹에서 같은 시점의 보정 전후를 비교할 수 있다.
- **Java Edition 26.3 내보내기**는 웹 편집본을 데이터팩 ZIP으로 내려받고, 블록 JSON을 CLI에서 NBT와 ZIP으로 변환할 수 있다. [검증 결과](EXPERIMENTS.md)

## 키 없이 웹 데모 실행

Windows와 Python 3.12 기준으로 저장소 루트에서 실행한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m photo2craft.cli serve
```

[로컬 뷰어](http://127.0.0.1:8000)에서 드래그로 회전하고 휠로 확대한다. 정면·오른쪽·뒷면 버튼으로 시점을 바꿀 수 있다. 초기 설치 후 실행에는 API 키와 인터넷 연결이 필요 없다. 종료는 `Ctrl+C`, 포트 지정은 `--port 8001`이다.

**고딕 주택 GLB 예제**에서 사진·Clay·48블록 보정 전후를 비교한다. 다른 건물은 동봉된 계획이나 개발 환경에서 준비한 GLB 결과로 볼 수 있다. [키 없는 GLB 재현과 Java 예제](examples/gothic-mesh/README.md)

동봉된 계획 예제를 CLI에서 재생성하려면 아래 명령을 실행한다. 출력 폴더의 `blocks.json`에는 좌표와 재질이 들어간다. [동봉 예제 검증](EXPERIMENTS.md#동봉-계획-기반-데모)

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli build examples\gothic\run-04\plan.json --photo examples\gothic\run-04\input.jpg --out outputs\gothic-demo
```

## 사진으로 GLB 요청

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[trellis]"
.\.venv\Scripts\python.exe -m photo2craft.cli trellis-auth
.\.venv\Scripts\python.exe -m photo2craft.cli generate-mesh examples\gothic\photo.jpg --out .local\trellis\gothic-cli
```

`HF token:`에 무료 계정 토큰을 하나씩 붙여넣고 마지막에 빈 Enter를 누른다. 토큰은 프로젝트 밖의 `%USERPROFILE%\.photo2craft\hf-tokens.txt`에 저장된다. 저장 개수는 `trellis-auth --list`로 확인한다. 세분화 토큰에는 ZeroGPU 잔량을 조회할 권한이 필요하다. [Hugging Face 잔량 조회 안내](https://huggingface.co/docs/huggingface_hub/main/guides/manage-spaces#track-your-zerogpu-quota)

CLI는 입력 사진을 공식 TRELLIS.2 Space에 전송한다. 생성 해상도는 **512**로 고정하며 목표는 100,000면, 텍스처 크기는 1024, 시드는 0이다. 등록 순서대로 공식 Space의 GPU 요청 시간인 240초 이상이 남은 무료 계정을 고른다. Space의 실행 횟수 제한도 적용된다. [공식 Space 코드](https://huggingface.co/spaces/microsoft/TRELLIS.2/blob/main/app.py)

GLB 생성이 계정의 GPU 잔량 부족으로 거절되면 같은 전처리 이미지로 다음 무료 계정에서 한 번 더 요청한다. 두 시도가 모두 실패하면 각 계정의 거절 사유와 요청 전 잔량을 출력한다. 요청 시간 자체가 무료 한도를 넘거나 실행 시간이 초과되면 해당 시도에서 종료하고 사유를 출력한다. [ZeroGPU 할당량](https://huggingface.co/docs/hub/spaces-zerogpu#usage-tiers)

완료하면 `model.glb`, `prepared.png`, `generation.json`을 저장한다. 실패하면 시도별 오류 기록과 확보한 전처리 이미지를 출력 폴더에 남긴다. 같은 사진과 설정으로 이미 완료된 출력 경로를 지정하면 저장된 GLB를 재사용한다. 현재 공식 API는 GLB 파일을 반환한다. 이전에 받은 Clay가 있으면 같은 GLB와 함께 비교에 사용할 수 있다.

## 사진을 기준으로 블록 보정

GLB·Clay와 원본 사진이 함께 있으면 검토 초안을 만들 수 있다. 여기서는 이 입력이 동봉된 고딕 예제를 사용한다. `--out`에는 새 폴더를 지정한다.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli prepare-mesh-review examples\gothic-mesh\model.glb --photo examples\gothic-mesh\photo.jpg --clay examples\gothic-mesh\clay --out outputs\gothic-review
```

검토 모델은 `gemini-3.5-flash-lite`다. Google AI Studio에서 결제가 설정되지 않은 프로젝트의 키를 준비해 `gemini-auth`로 등록한다. 키는 화면에 표시되지 않으며 Git에서 제외된 `.local/gemini-key.txt`에 저장된다. 제출용 ZIP에서 이 파일을 제외한다. `GEMINI_FREE_API_KEY` 환경 변수가 있으면 저장된 키보다 우선한다. [Gemini 요금표](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [Gemini 결제 설정](https://aistudio.google.com/docs/billing)

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli gemini-auth
.\.venv\Scripts\python.exe -m photo2craft.cli finish-mesh-review outputs\gothic-review --photo-layout
.\.venv\Scripts\python.exe -m photo2craft.cli serve --mesh-result outputs\gothic-review\result
```

Gemini가 원본 사진에서 부위별 재질과 창문 위치를 정하면 로컬 코드가 GLB에서 찾은 벽 격자에 사각창과 삼각창을 그린다. Clay와 텍스처는 비교에 사용한다. 사진과 가까운 Clay 시점을 알고 있으면 `--window-view 4`처럼 번호를 지정할 수 있다.

`result`에는 보정 전후 블록 JSON과 `gemini-response.json`이 저장된다. `mesh-review.json`에서 적용·보류된 창을 확인하고 `windows-preview.jpg`에서 창 배치를 비교할 수 있다. 접속 실패나 무료 한도로 완료되지 않았으면 같은 초안에서 검토 명령을 다시 실행한다. 키 없이 재현하려면 별도 폴더에 같은 설정으로 초안을 준비한다. 기존 `--photo-layout`과 시점 옵션을 사용하고 `--response`로 저장된 응답 파일을 넘긴다.

이전 면 보정이나 창문 윤곽 투영과 비교하려면 각 모드마다 `prepare-mesh-review --out`으로 별도 초안을 만든다. 면 보정은 해당 폴더에 `finish-mesh-review`를 실행하고, 창문 투영은 `--windows`를 붙여 실행한다. 각 초안에는 `result`를 한 번만 생성할 수 있다.

원본과 Clay의 창 전체 윤곽을 비교하는 실험은 별도 초안에 `finish-mesh-review --photo-clay --window-view 2`로 실행한다. `2`는 고딕 예제의 시점이며 모델마다 사진과 가까운 Clay 번호를 지정한다. 첫 Gemini 요청에서 사진의 창과 색을 찾고, 두 번째 요청에서 같은 번호의 창을 Clay에 대응시킨다. `result/photo-windows.jpg`에서 사진 인식 결과를, `mesh-review.json`에서 대응과 적용 수를 확인한다. Clay 검토가 끊기면 같은 명령으로 저장된 사진 응답부터 이어간다. 키 없이 재현하려면 이 모드로 받은 `photo-clay-response.json`과 같은 사진·GLB·Clay를 사용하고, 별도 초안에서 `--response`와 같은 시점 옵션을 지정한다.

같은 Clay 창에 제안이 겹치면 주변 창 배열과 맞는 대응을 선택한다. 배열로도 결정할 수 없으면 둘 다 보류한다. 제안 윤곽이 창의 일부만 덮고 GLB에서 이어지는 홈 한 곳을 확인할 수 있으면 그 홈의 범위로 넓힌다.

창과 열린 공간을 함께 검토하는 실험은 별도 초안에서 `finish-mesh-review --facade-review --window-view 2`로 실행한다. 사진과 Clay를 한 요청으로 보내며 창 외곽에 `glass`를 배치한다. GLB에서 확인된 관통부와 열린 입구의 빈 블록은 보정 중 보호한다. `windows-preview.jpg`에서 녹색은 적용한 창, 청록색은 확인한 개구부, 주황색은 보류 후 위치가 있는 제안이다. 키 없이 재현할 때는 같은 초안을 새 폴더에 준비하고 `--response`에 저장된 `facade-review-response.json`을 지정한다.

반복 창의 벽·층별 개수와 좌우 순서를 받으면, 사진에서 분리된 창이 블록에서 맞닿는 경우 그 사이에 벽 한 칸을 남긴다. `mesh-review.json`의 `windows.rows`에서 요청한 개수와 적용된 창을 비교할 수 있다.

## 저장된 GLB의 오프라인 변환과 비교

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli voxelize examples\gothic-mesh\model.glb --photo examples\gothic-mesh\photo.jpg --clay examples\gothic-mesh\clay --out outputs\gothic-mesh
.\.venv\Scripts\python.exe -m photo2craft.cli serve --mesh-result outputs\gothic-mesh
```

다른 GLB로 실행하려면 입력과 출력 경로를 바꾼다. 출력 경로는 새 폴더로 지정한다. `--photo`와 `--clay`는 선택 사항이다. `generate-mesh`로 받은 GLB는 `--clay`를 생략해 변환한다. Clay가 있으면 같은 GLB의 Clay 폴더를 지정한다. 기본 최장변은 48블록이며 `--extent`로 16~64블록을 설정할 수 있다. `--front-yaw`는 모델을 수평으로 회전하는 각도다.

메시 표면을 흰색 콘크리트 블록으로 변환하고 자동 보정을 적용한다. Clay로 외곽 잡음을 정리할 때 GLB에서 이어진 지붕과 벽의 같은 높이의 줄을 보호한다. 이후에는 GLB의 깊이·경사와 블록 연결성을 기준으로 표면을 정리하고, 지면 높이가 확인된 벽 아래 틈을 메운다. `blocks.json`은 최종 결과이며 `blocks-before.json`은 보정 전 변환본이다. [로컬 뷰어](http://127.0.0.1:8000)에서 **보정 전**과 **보정 후**를 같은 Clay 시점으로 비교할 수 있다. 변환과 비교는 API 키 없이 로컬에서 실행한다.

`voxelize` 또는 `finish-mesh-review`에 `--straighten-posts`를 추가하면 반복되는 얇은 기둥을 다듬는다. GLB에서 폭 1블록 이하이고 중심 이동이 반 블록 이하인 기둥이 같은 줄에 세 개 이상 있으며 각각 위아래에 연결될 때, 중심을 통과하는 기존 블록 한 열을 남긴다. 넓은 받침과 연결부, 유리창을 보호한다. `mesh-review.json`의 `posts`에서 적용 위치와 제거 수를 확인할 수 있다. 저장된 검토 응답과 함께 실행하면 이 과정도 키 없이 재현된다.

### 저장된 결과의 직선 경계 보정

`review-edges`는 저장된 결과의 수평·수직·격자 대각선에서 양쪽이 이어지고 바로 안쪽에 지지가 있는 1~3블록 틈을 찾는다. `edge-details`의 번호별 이미지에서 원본 사진과 같은 시점의 Clay·블록 확대를 보고 복원할 후보를 고른다. 원본 사진은 전체 구도를 보여 주며 해당 위치를 투영하는 기준은 Clay와 블록이다. 보이는 면이 없는 후보는 투영 위치만 표시한다.

복원할 때 `--from-scan`에 검토한 `edge-candidates.json`을 지정하고, 처음 검사한 결과 폴더와 GLB를 그대로 사용한다. 블록·GLB·사진·Clay·격자 또는 선택한 후보의 좌표와 조건이 달라지면 현재 입력으로 다시 검사해야 한다. 검출된 관통부와 재질이 모호한 후보는 보호한다. 각 명령의 출력은 새 폴더에 저장된다. 아래 동봉 예시의 후보 1은 현관 하단 틈 2칸이다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli review-edges examples\gothic-mesh --mesh examples\gothic-mesh\model.glb --view 2 --out outputs\gothic-edge-scan
.\.venv\Scripts\python.exe -m photo2craft.cli review-edges examples\gothic-mesh --mesh examples\gothic-mesh\model.glb --view 2 --from-scan outputs\gothic-edge-scan\edge-candidates.json --select 1 --out outputs\gothic-edge-repair
```

`edge-candidates.json`에서 좌표·재질·보호 사유와 확대 이미지 경로를 확인할 수 있다. 복원 결과의 `edge-comparison-02.jpg`는 추가한 블록을 빨간색으로 표시한다. 뷰어용 보정 전후 JSON을 포함하며 이 단계는 로컬에서 재현된다.

GLB 결과의 **블록 편집**에서 **영역 선택** 또는 **블록 하나**를 고른다. 영역 선택은 3D 화면에서 서로 마주 보는 두 모서리 블록을 클릭한다. 선택된 직육면체의 블록을 주황색으로 확인하고 **선택 제거**로 적용한다. **되돌리기**는 직전 제거를 취소한다. **블록 JSON 저장**으로 편집본을 내려받을 수 있다. 편집 상태는 탭을 새로고침하면 초기화된다.

## Minecraft Java Edition 26.3에 배치

웹에서 **Java 데이터팩 저장**을 누르면 화면의 현재 편집본을 ZIP으로 내려받는다. 저장한 블록 JSON을 변환할 때는 아래 명령을 실행한다. 출력 폴더에 구조물 NBT와 데이터팩 ZIP이 생긴다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli export-java examples\gothic-mesh\java\blocks-edited.json --out outputs\gothic-java
```

1. `photo2craft-building.zip`을 월드의 `datapacks` 폴더에 넣는다. 기본 설치는 `%APPDATA%\.minecraft\saves\<월드 이름>\datapacks`다.
2. 명령 권한이 있는 월드를 열고 `/reload`를 실행한다.
3. 빈 장소에서 `/place template photo2craft:building ~ ~ ~`로 놓는다. 내보내기는 블록이 있는 좌표만 포함하므로 빈 공간은 배치 장소의 기존 블록 상태를 따른다.

[동봉된 데이터팩](examples/gothic-mesh/java/photo2craft-building.zip) · [Java 26.3 공식 변경 사항](https://www.minecraft.net/en-us/article/minecraft-java-edition-26-3)

[실험 기록](EXPERIMENTS.md) · [출처와 라이선스](REFERENCES.md)
