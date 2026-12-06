# 실행 및 재현 가이드

## 키 없이 웹 데모 실행

Windows와 Python 3.12 기준으로 저장소 루트에서 실행한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli serve
```

[로컬 뷰어](http://127.0.0.1:8000)에서 드래그로 회전하고 휠로 확대한다. 정면·오른쪽·왼쪽·뒷면 버튼으로 시점을 바꿀 수 있다. 초기 설치 후 실행에는 API 키와 인터넷 연결이 필요 없다. 종료는 `Ctrl+C`, 포트 지정은 `--port 8001`이다.

**고딕 주택**에서 입력 사진, GLB, 최장변 48블록의 보정 전후를 비교한다. 동봉 보정본은 6,827블록이다. 상단 **블록 변환**은 선택한 건물의 기본 크기로 시작한다. 3D 보기 위의 결과 목록에서 저장 보정본과 새 변환 결과를 고를 수 있다. **내 사진·GLB 열기**에서는 같은 건물의 사진과 미리 생성한 GLB를 선택하고 첫 크기를 32·48·64블록 중에서 고른다. 로컬 서버가 실행되는 동안 변환 결과를 다시 볼 수 있고, 같은 탭에서 결과를 바꿔도 이전 블록 편집을 유지한다. [키 없는 GLB 재현과 Java 예제](../examples/gothic-mesh/README.md)

저장소에는 512 해상도 고딕 주택 예제가 동봉되어 있다. 작업 폴더의 `.local`에 해당 입력이 있으면 슈뢰더 주택, 신규 주택 렌더, Ash Street School도 목록에 나타난다. GLB가 일치하는 로컬 보정본이 있으면 함께 열린다. 보정본이 없는 건물은 입력 GLB가 표시되며 **블록 변환**을 눌러 시작할 수 있다. 별도의 결과 폴더를 추가하려면 `serve --mesh-result <결과 폴더>`를 사용한다.

로컬 작업 폴더에서 최신 결과는 `outputs/current/`에 있다. 건물별 재변환 기준은 `examples/`와 `outputs/references/`에 있으며, 슈뢰더의 입력과 저장 보정본은 `.local/cases/schroder/`에 있다. 새 CLI 결과는 `outputs/runs/` 아래에 저장한다.

학교 예제는 같은 GLB의 정면과 뒷면을 비교해 확인한 벽돌색을 저장된 뒷벽 구간에 적용한다. 변환 중에는 로컬에서 GLB와 벽면 깊이를 확인한다. 해당 GLB를 CLI에서 변환할 때는 `voxelize`에 `--wall-reference examples\ash-street\wall-reference.json`을 붙이면 재현할 수 있다.

연결된 지붕과 외벽은 GLB의 깊이, 색조, 질감이 같은 부위로 확인될 때 대표 재질을 공유한다. 기둥은 GLB에서 폭이 일정한 몸통을 확인해 재질을 통일한다. 창 유리와 검토한 현관 재질은 보존한다.

동봉된 계획 예제를 CLI에서 재생성하려면 아래 명령을 실행한다. 출력 폴더의 `blocks.json`에는 좌표와 재질이 들어간다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli build examples\gothic\run-04\plan.json --photo examples\gothic\run-04\input.jpg --out outputs\runs\gothic-demo
```

## 선택 기능인 TRELLIS.2 GLB 요청

2026년 12월 2일 공식 Space 업데이트 이후, 프로젝트가 12월 4일에 보낸 512 해상도 생성 요청에는 360초가 필요해 무료 한도 300초를 넘겼다. 웹에서 새 건물을 변환하려면 사진과 미리 생성한 GLB를 함께 선택한다. [12월 2일 Space 업데이트](https://huggingface.co/spaces/microsoft/TRELLIS.2/commit/f345c5274b7c85fdd3ea3031033ec75ae5dd8284)

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[trellis,mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli trellis-auth
.\.venv\Scripts\python.exe -m photo2craft.cli generate-mesh examples\gothic\photo.jpg --out outputs\runs\trellis\gothic-cli
```

`HF token:`에 무료 계정 토큰을 하나씩 붙여넣고 마지막에 빈 Enter를 누른다. 토큰은 프로젝트 밖의 `%USERPROFILE%\.photo2craft\hf-tokens.txt`에 저장된다. 저장 개수는 `trellis-auth --list`로 확인한다. 세분화 토큰에는 ZeroGPU 잔량을 조회할 권한이 필요하다. [Hugging Face 잔량 조회 안내](https://huggingface.co/docs/huggingface_hub/main/guides/manage-spaces#track-your-zerogpu-quota)

CLI는 입력 사진을 공식 TRELLIS.2 Space에 전송한다. 생성 해상도는 **512**로 고정하며 목표는 100,000면, 텍스처 크기는 1024, 시드는 0이다. 등록 순서대로 GPU 잔량이 240초 이상인 무료 계정을 고른다. 240초는 CLI의 계정 선택 기준이다. 실제 생성 요청 시간과 실행 횟수는 Space에서 정한다. [공식 Space 코드](https://huggingface.co/spaces/microsoft/TRELLIS.2/blob/main/app.py)

GLB 생성이 계정의 GPU 잔량 부족으로 거절되면 같은 전처리 이미지로 다음 무료 계정에서 한 번 더 요청한다. 두 시도가 모두 실패하면 각 계정의 거절 사유와 요청 전 잔량을 출력한다. 요청 시간 자체가 무료 한도를 넘거나 실행 시간이 초과되면 해당 시도에서 종료하고 사유를 출력한다. [ZeroGPU 할당량](https://huggingface.co/docs/hub/spaces-zerogpu#usage-tiers)

완료하면 `model.glb`, `prepared.png`, `generation.json`을 저장한다. `[mesh]` 의존성이 있으면 같은 GLB에서 렌더링한 8개 시점도 `preview/`에 저장한다. 실패하면 시도별 오류 기록과 확보한 전처리 이미지를 출력 폴더에 남긴다. 같은 사진과 설정으로 이미 완료된 출력 경로를 지정하면 저장된 GLB를 재사용한다.

## 사진을 기준으로 블록 보정

### 원본 사진과 6방향 정투영으로 창 위치 검토

`--orthographic`으로 실험 경로를 사용할 수 있다. 사진에서 창을 먼저 표시하고, 같은 벽의 기준점으로 앞·뒤·좌·우 정투영에 윤곽을 옮긴다. 위·아래를 포함한 6방향은 같은 블록 격자에서 생성한다. 벽에서 확인된 블록에 유리를 넣고, 확인할 수 없는 창은 보류 이유와 함께 남긴다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli prepare-mesh-review examples\gothic-mesh\model.glb --photo examples\gothic-mesh\photo.jpg --orthographic --out outputs\runs\gothic-ortho
.\.venv\Scripts\python.exe -m photo2craft.cli finish-mesh-review outputs\runs\gothic-ortho
```

실제 사진 인식과 외벽 대응에는 기존 Gemini 설정이 필요하다. 저장된 `orthographic-response.json`을 `--response`로 지정하면 같은 사진·GLB·격자·정투영 자료에서 다시 적용할 수 있다. `result/photo-features.jpg`에는 사진에 표시한 번호가, `result/orthographic`에는 방향별 참고·대응·블록 이미지가 들어간다. `mesh-review.json`은 적용과 보류를 구분하고 적용한 블록 좌표를 기록한다. 이 경로는 현재 창 위치와 재질을 검토하며 기단·지붕·기둥은 사진 특징 목록에 기록한다.

초안의 `wall-map/`에는 GLB 깊이에서 분리한 외벽의 6방향 이미지가 있다. 여러 방향에서 보이는 같은 외벽에는 동일한 번호가 붙는다. `wall-map.json`에는 격자상의 외벽 범위, 위·아래에서 보이는 부분과 공유 모서리 후보가 기록된다. 평면 거리와 연결성을 함께 고려하는 [CGAL Shape Detection](https://doc.cgal.org/latest/Shape_detection/index.html)의 접근을 참고했다.

완료한 검토의 `result/photo-walls.png`는 선택한 GLB 벽을 원본 사진에 겹친 진단 이미지다. 흰 점은 사진 기준점이고, `photo-walls.json`에는 벽 후보별 기준 영역 겹침과 선택·보류 이유가 있다. 사진 경계와 GLB 경계가 얼마나 일치하는지 확인할 수 있으며 기존 창 보정의 재현 결과는 별도로 볼 수 있다.

`align-mesh-photo`는 사진 속 외곽과 벽 윤곽을 얻은 뒤, 번호를 붙인 GLB 외벽을 같은 카메라에서 투영해 대응을 비교하는 실험이다. 외곽, 벽 영역, 공유 모서리가 맞는지 평가하며 확인 근거가 한 벽에만 있거나 동률에 가까운 후보는 보류한다. [사진과 3D 구조선 정합 참고](https://www.cs.hunter.cuny.edu/~ioannis/CVIU_LiuStamos_2012.pdf)

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli align-mesh-photo outputs\runs\gothic-ortho --out outputs\runs\gothic-alignment
```

Gemini에는 사진만 보내 윤곽을 받는다. `--photo-evidence`에 결과의 `photo-evidence.json`을 지정하면 같은 사진의 윤곽을 로컬에서 재사용할 수 있다. `photo-alignment.png`의 옅은 노란 선은 사진 윤곽, 옅은 파란 선은 GLB 외곽이다. 물음표가 붙은 벽은 보류된 후보이며, 원인과 카메라 값은 `wall-alignment.json`에서 확인할 수 있다. 이 명령은 정합 결과를 미리 보는 단계다.

한 사진 영역 안에서 긴 세로 경계가 감지되면 두 영역으로 나눠 다시 맞춰 본다. 이미지 양쪽의 밝기 차와 서로 다른 방향의 GLB 벽이 같은 모서리를 공유하는지 함께 확인한다. 채택한 분리선은 초록색으로 표시한다. `wall_splits`에는 분리 후보와 보류 이유가, `photo_walls_used`에는 정합에 사용한 최종 사진 윤곽이 기록된다. 사진을 나눌 근거가 있어도 GLB 방향이 비슷한 점수로 경쟁하면 벽 대응은 보류할 수 있다.

분리한 두 벽과 겹치지 않는 사진 외벽이 있으면, 두 벽과 건물 외곽으로만 방향 후보를 먼저 구한다. 별도 외벽으로 각 방향의 투영을 비교하고, 여러 카메라 위치에서 일관되게 차이가 날 때 방향을 선택한다. `orientation_validation`에서 비교한 외벽과 후보별 겹침 정도를 확인할 수 있다.

`project-mesh-windows`는 정합된 외벽마다 사진을 정면으로 펴고, 사진 외벽과 GLB 외벽의 경계가 더 잘 겹치는 경우에 위치를 보정한다. 창 윤곽은 벽의 블록 격자로 옮긴다. 사진에서 어느 벽에 있는지 모호하거나 격자에서 해당 벽이 충분히 이어지지 않는 창은 보류한다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli project-mesh-windows outputs\runs\gothic-ortho --alignment outputs\runs\gothic-alignment\wall-alignment.json --out outputs\runs\gothic-windows
```

Gemini가 정면으로 편 사진에서 창문·문·개구부의 윤곽을 읽는다. 같은 벽에서 거의 맞닿고 위아래 높이가 일치하는 두 창 칸은 블록 격자에서도 겹치면 한 틀로 묶는다. `--photo-features`에 저장된 `photo-features.json` 또는 같은 검토 초안의 `orthographic-response.json`을 지정하면 오프라인으로 재현할 수 있다. 결과의 `rectified-walls/`에 정면 사진, `orthographic/`에 적용 전후 블록 이미지가 들어간다. `blocks.json`에는 창으로 선택한 블록의 유리 재질이 저장되고, `mesh-review.json`에는 각 창의 적용·보류 사유가 기록된다.

### 사진과 아래쪽 정투영으로 기단 수평화

`level-mesh-foundation`은 본체 아래에 반복되는 접촉 높이를 찾아 사진 속 외벽 하단과 비교한다. 기단 주변의 짧은 높이 차이를 채우거나 정리하고, 사진에서 건물 밖으로 확인되는 낮은 전경만 제거한다. 높은 밑면, 사진에서 확인한 계단·개구부, 상부 구조의 연결성을 확인한다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli level-mesh-foundation outputs\runs\gothic-ortho --alignment outputs\runs\gothic-alignment\wall-alignment.json --block-result outputs\runs\gothic-windows --out outputs\runs\gothic-foundation
```

`--block-result`는 같은 격자의 창 보정 결과를 재사용해 유리 재질을 이어서 적용한다. 별도로 저장한 계단·개구부 윤곽은 `--photo-features`로 넘길 수 있다. `foundation-before.png`와 `foundation-after.png`를 비교하면 채택된 영역의 접촉 높이를 볼 수 있다. `mesh-review.json`에 기단 높이, 채택된 열 수, 작업 범위 아래에 남은 부분을 기록한다.

### 기존 Clay 검토와 저장 응답 재현

TRELLIS.2 GLB와 원본 사진으로 검토 초안을 만든다. `--clay`를 생략하면 검토용 시점 8장을 로컬에서 렌더링한다. 같은 GLB의 저장된 Clay를 사용하려면 `--clay`에 그 폴더를 지정한다. `--out`에는 새 폴더를 지정한다.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli prepare-mesh-review examples\gothic-mesh\model.glb --photo examples\gothic-mesh\photo.jpg --out outputs\runs\gothic-review
```

검토 모델은 `gemini-3.5-flash-lite`다. Google AI Studio에서 결제가 설정되지 않은 프로젝트의 키를 준비해 `gemini-auth`로 등록한다. 키는 화면에 표시되지 않으며 Git에서 제외된 `.local/gemini-key.txt`에 저장된다. 제출용 ZIP에서 이 파일을 제외한다. `GEMINI_FREE_API_KEY` 환경 변수가 있으면 저장된 키보다 우선한다. [Gemini 요금표](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [Gemini 결제 설정](https://aistudio.google.com/docs/billing)

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli gemini-auth
.\.venv\Scripts\python.exe -m photo2craft.cli finish-mesh-review outputs\runs\gothic-review --photo-layout
.\.venv\Scripts\python.exe -m photo2craft.cli serve --mesh-result outputs\runs\gothic-review\result
```

Gemini가 원본 사진에서 부위별 재질과 창문 위치를 정하면 로컬 코드가 GLB에서 찾은 벽 격자에 사각창과 삼각창을 그린다. Clay와 텍스처는 비교에 사용한다. 사진과 가까운 Clay 시점을 알고 있으면 `--window-view 4`처럼 번호를 지정할 수 있다.

`result`에는 보정 전후 블록 JSON과 `gemini-response.json`이 저장된다. `mesh-review.json`에서 적용·보류된 창을 확인하고 `windows-preview.jpg`에서 창 배치를 비교할 수 있다. 배치를 보류해도 기존 벽면이 확인된 칸에는 GLB 재질을 남긴다. 보류 항목의 `preserved_texture_blocks`는 원래 재질을 남긴 칸 수다. 접속 실패나 무료 한도로 완료되지 않았으면 같은 초안에서 검토 명령을 다시 실행한다. 키 없이 재현하려면 별도 폴더에 같은 설정으로 초안을 준비한다. 기존 `--photo-layout`과 시점 옵션을 사용하고 `--response`로 저장된 응답 파일을 넘긴다.

이전 면 보정이나 창문 윤곽 투영과 비교하려면 각 모드마다 `prepare-mesh-review --out`으로 별도 초안을 만든다. 면 보정은 해당 폴더에 `finish-mesh-review`를 실행하고, 창문 투영은 `--windows`를 붙여 실행한다. 각 초안에는 `result`를 한 번만 생성할 수 있다.

사진에서 찾은 창을 벽에 투영하려면 별도 초안에 `finish-mesh-review --photo-clay --window-view 2`를 실행한다. `2`는 고딕 예제의 시점이며 모델마다 사진과 가까운 Clay 번호를 지정한다. 첫 Gemini 요청에서 사진의 창과 색을 찾는다. 다음 요청에서 벽과 대응하는 네 점을 받으면 로컬에서 사진의 창 윤곽을 투영한다. 벽 기준점이 불확실한 경우에는 Clay에서 확인한 윤곽을 사용할 수 있다. `result/photo-windows.jpg`에서 사진 인식 결과를, `mesh-review.json`에서 사진 후보·벽 대응·적용 수를 확인한다. Clay 검토가 끊기면 같은 명령으로 저장된 사진 응답부터 이어간다. 키 없이 재현하려면 이 모드로 받은 `photo-clay-response.json`과 같은 사진·GLB·Clay를 사용하고, 별도 초안에서 `--response`와 같은 시점 옵션을 지정한다.

같은 Clay 창에 제안이 겹치면 주변 창 배열과 맞는 대응을 선택한다. 배열로도 결정할 수 없으면 둘 다 보류한다. 제안 윤곽이 창의 일부만 덮고 GLB에서 이어지는 홈 한 곳을 확인할 수 있으면 그 홈의 범위로 넓힌다.

창과 열린 공간을 함께 검토하는 실험은 별도 초안에서 `finish-mesh-review --facade-review --window-view 2`로 실행한다. 사진과 Clay를 한 요청으로 보내며 창 외곽에 `glass`를 배치한다. GLB에서 확인된 관통부와 열린 입구의 빈 블록은 보정 중 보호한다. `windows-preview.jpg`에서 녹색은 적용한 창, 청록색은 확인한 개구부, 주황색은 보류 후 위치가 있는 제안이다. 키 없이 재현할 때는 같은 초안을 새 폴더에 준비하고 `--response`에 저장된 `facade-review-response.json`을 지정한다.

반복 창의 벽·층별 개수와 좌우 순서를 받으면, 사진에서 분리된 창이 블록에서 맞닿는 경우 그 사이에 벽 한 칸을 남긴다. `mesh-review.json`의 `windows.rows`에서 요청한 개수와 적용된 창을 비교할 수 있다.

## 저장된 GLB의 오프라인 변환과 비교

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli voxelize examples\gothic-mesh\model.glb --photo examples\gothic-mesh\photo.jpg --clay examples\gothic-mesh\clay --out outputs\runs\gothic-mesh
.\.venv\Scripts\python.exe -m photo2craft.cli serve --mesh-result outputs\runs\gothic-mesh
```

다른 GLB로 실행하려면 입력과 출력 경로를 바꾼다. 출력 경로는 새 폴더로 지정한다. `--photo`는 비교할 원본 사진을 추가한다. `--clay`를 생략하면 GLB에서 8개 시점의 미리보기를 만든다. 같은 GLB의 Clay가 있으면 해당 폴더를 지정할 수 있다. 기본 최장변은 48블록이며 `--extent`로 16~96블록을 설정할 수 있다. `--front-yaw`는 모델을 수평으로 회전하는 각도다.

메시의 텍스처를 Minecraft 블록 재질로 매칭하고 자동 보정을 적용한다. 같은 벽이나 지붕 면에서 색과 깊이가 조금씩 바뀌는 영역은 대표 재질로 묶는다. 색이나 깊이 차이가 뚜렷한 부분은 별도로 판단한다. 사용할 텍스처가 없으면 흰색 콘크리트를 쓴다. 외곽 잡음을 정리할 때 이어진 지붕과 벽을 보호하고, GLB의 깊이·경사와 블록 연결성을 기준으로 표면과 벽 아래 틈을 정리한다. `blocks.json`은 최종 결과이며 `blocks-before.json`은 보정 전 변환본이다. [로컬 뷰어](http://127.0.0.1:8000)에서 **보정 전**과 **보정 후**를 같은 시점으로 비교할 수 있다. 변환과 비교는 API 키 없이 로컬에서 실행한다.

`voxelize` 또는 `finish-mesh-review`에 `--straighten-posts`를 추가하면 반복되는 얇은 기둥을 다듬는다. GLB에서 폭 1블록 이하이고 중심 이동이 반 블록 이하인 기둥이 같은 줄에 세 개 이상 있으며 각각 위아래에 연결될 때, 중심을 통과하는 기존 블록 한 열을 남긴다. 넓은 받침과 연결부, 유리창을 보호한다. `mesh-review.json`의 `posts`에서 적용 위치와 제거 수를 확인할 수 있다. 저장된 검토 응답과 함께 실행하면 이 과정도 키 없이 재현된다.

### GLB에서 확인한 문과 수풀 표시

뷰어에서 고딕 512와 신규 주택 렌더를 **블록 변환**하면 검토한 문 영역을 같은 GLB의 표면 깊이에 맞춰 표시한다. 고딕의 수풀은 정면 투영에서 초록색이 확인된 겉면에 참나무 잎을 배치한다. 좌표와 깊이가 일치하는 기존 블록의 재질만 바꾸며, 데이터팩에서는 참나무 잎에 지속 속성을 저장한다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli voxelize examples\gothic-mesh\model.glb --photo examples\gothic-mesh\photo.jpg --detail-reference examples\gothic-mesh\detail-reference.json --out outputs\runs\gothic-front-details
```

`--detail-reference` 파일에는 같은 GLB의 해시, 정면 각도, 정투영에서 확인한 영역과 깊이가 들어간다. `mesh-review.json`의 `surface_details`에서 표시된 좌표와 보류 사유를 확인한다.

### 지정한 바닥 높이로 채우기

뷰어의 블록 편집에서 모서리 블록의 `(X, Y, Z)`를 읽어 대상 범위를 정한다. 같은 GLB, `--extent`, `--front-yaw`에서 `voxelize` 또는 `finish-mesh-review`에 `--floor-plan floor.json`을 붙인다. 아래 좌표는 작성 형식 예시다. `x`와 `z`는 양 끝을 포함한다.

```json
{
  "regions": [
    {"mode": "foundation", "x": [4, 15], "z": [8, 12], "y": 0, "max_fill": 2},
    {"mode": "surface", "x": [4, 15], "z": [8, 12], "y": 5, "max_fill": 1}
  ],
  "protected": [{"x": [9, 10], "z": [8, 9]}]
}
```

`foundation`은 기존 벽 아래를 수평 기준까지 내리고, `surface`는 낮은 상판을 기준까지 올린다. 해당 높이의 기존 블록에 이어진 열만 채우며 `max_fill`은 열당 최대 채움 높이다. 계단과 입구를 `protected`에 지정하면 해당 열을 보호한다. GLB에서 확인된 관통부도 보호한다. 적용한 구역·기준 높이·추가 블록 수는 `mesh-review.json`의 `floor_correction`에 기록한다.

### 저장된 결과의 직선 경계 보정

`review-edges`는 저장된 결과의 수평·수직·격자 대각선에서 양쪽이 이어지고 바로 안쪽에 지지가 있는 1~3블록 틈을 찾는다. `edge-details`의 번호별 이미지에서 원본 사진과 같은 시점의 Clay·블록 확대를 보고 복원할 후보를 고른다. 원본 사진은 전체 구도를 보여 주며 해당 위치를 투영하는 기준은 Clay와 블록이다. 보이는 면이 없는 후보는 투영 위치만 표시한다.

복원할 때 `--from-scan`에 검토한 `edge-candidates.json`을 지정하고, 처음 검사한 결과 폴더와 GLB를 그대로 사용한다. 블록·GLB·사진·Clay·격자 또는 선택한 후보의 좌표와 조건이 달라지면 현재 입력으로 다시 검사해야 한다. 검출된 관통부와 재질이 모호한 후보는 보호한다. 각 명령의 출력은 새 폴더에 저장된다. 아래 동봉 예시의 후보 1은 현관 하단 틈 2칸이다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli review-edges examples\gothic-mesh --mesh examples\gothic-mesh\model.glb --view 2 --out outputs\runs\gothic-edge-scan
.\.venv\Scripts\python.exe -m photo2craft.cli review-edges examples\gothic-mesh --mesh examples\gothic-mesh\model.glb --view 2 --from-scan outputs\runs\gothic-edge-scan\edge-candidates.json --select 1 --out outputs\runs\gothic-edge-repair
```

`edge-candidates.json`에서 좌표·재질·보호 사유와 확대 이미지 경로를 확인할 수 있다. 복원 결과의 `edge-comparison-02.jpg`는 추가한 블록을 빨간색으로 표시한다. 뷰어용 보정 전후 JSON을 포함하며 이 단계는 로컬에서 재현된다.

### 모서리와 지붕 윤곽 비교

`review-outline`에 변환 결과와 그 결과를 만든 GLB를 지정한다. GLB의 인접한 두 면이 만나는 윤곽을 찾고, 한 블록 이내에서 돌기나 빈 칸을 정리한다. 기존 블록의 재질, 유리 주변, 확인된 관통부를 보호한다. 윤곽 일치와 블록 연결성을 통과한 구간만 적용하며, 구간별 변경과 보류 사유를 `mesh-review.json`의 `outline`에 저장한다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli review-outline outputs\runs\gothic-mesh --mesh examples\gothic-mesh\model.glb --out outputs\runs\gothic-outline
.\.venv\Scripts\python.exe -m photo2craft.cli serve --mesh-result outputs\runs\gothic-outline
```

뷰어에서 기존 변환과 윤곽을 정리한 결과를 **보정 전**과 **보정 후**로 비교할 수 있다.

### 분리 조각 검토와 정리

`review-components`는 변환에 사용한 GLB를 기준으로 본체와 떨어진 블록 묶음을 찾는다. `component-scan.json`에서 번호, 좌표, 재질, 주변에 본체가 있는 범위와 GLB에서 대응하는 메시 조각을 확인한다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli review-components outputs\runs\gothic-mesh --mesh examples\gothic-mesh\model.glb --out outputs\runs\component-scan
```

검토한 조각을 적용하려면 같은 블록 결과와 GLB를 지정하고 `--from-scan`에 검토 자료, `--select`에 확인한 번호를 넘긴다. 유리, GLB 본체와 이어진 메시, GLB의 축 방향 윤곽을 보호한다. `serve --mesh-result <새 결과 폴더>`에서 조각 정리 전후를 볼 수 있다.

### GLB 텍스처에서 확인한 창을 개구부로 만들기

`glb-windows`는 외벽 네 방향의 정투영 텍스처, 깊이, 블록 격자를 저장한다. GLB 텍스처에서 확인한 창의 둘레를 `window-plan.json`의 `windows`에 기록한다. 항목에는 고유한 `id`, `direction`(`front`, `right`, `back`, `left`), `outline_xy`가 들어간다. 좌표는 해당 방향의 `*-texture.png`에서 왼쪽 위를 `[0, 0]`, 오른쪽 아래를 `[1000, 1000]`으로 잡는다. 꼭짓점은 둘레 순서로 넣는다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli glb-windows examples\gothic-mesh\model.glb --out outputs\runs\gothic-glb-scan
.\.venv\Scripts\python.exe -m photo2craft.cli glb-windows examples\gothic-mesh\model.glb --windows outputs\runs\gothic-glb-scan\window-plan.json --out outputs\runs\gothic-glb-windows
```

두 실행에 같은 GLB, `--extent`, `--front-yaw`를 사용한다. 벽보다 안쪽에 있는 창으로 확인되면 주변 블록을 정리하고 유리를 한 칸 들어가게 배치한다. 관통부, 벽 연결성, 앞을 가리는 블록을 검사하고 근거가 부족한 창은 사유와 함께 보류한다. 적용·보류 결과는 `mesh-review.json`에 기록한다. `--photo`로 지정한 사진은 웹 비교 화면에 표시한다.

## 웹 블록 편집

GLB 결과의 **블록 편집**에서 **앞·뒤·왼쪽·오른쪽·위·아래**를 고른다. **겉면**에서는 각 칸에 가장 가까운 블록을, **단면**에서는 선택한 좌표에 있는 한 겹을 본다. 범위를 드래그하고 **3D에서 확인**을 누르면 같은 좌표가 강조된다. **선택 제거**, **재질 적용**, **되돌리기**로 결과를 편집한다. 3D에서 두 모서리를 찍거나 블록 하나를 고르는 도구도 있다.

**밝기 조절**에서 전체 또는 선택 영역을 고르고 슬라이더를 움직인다. 같은 계열에서 최대 두 단계까지 더 밝거나 어두운 블록을 미리 본다. 해당 방향의 재질이 있는 블록만 교체 대상이 되며 유리와 잎은 보호한다. **밝기 적용**을 눌러 편집본에 반영하면 블록 JSON과 Java 데이터팩에 같은 재질이 저장된다. **되돌리기**는 밝기 변경을 한 번에 취소한다.

변환 후 **크기 조절**의 ▲·▼로 최장변을 1블록씩 조절하거나 16~96 사이의 정수를 입력한다. **새 크기 미리보기**를 누르면 원래 GLB를 새 격자로 변환하고 윤곽·창·문·재질 보정을 다시 실행한다. 예제에 저장된 GLB 검토 기준도 새 격자에 적용한다. 축소하면 블록 한 칸보다 얇은 틈이나 장식은 단순해질 수 있다.

새 변환에서는 GLB의 두 면에서 확인되는 모서리를 정리한다. 외벽·지붕·바닥에 가려져 있고 건물의 연결에 필요하지 않은 내부 블록을 제거한다. 같은 표면이 둘러싼 작은 명암 얼룩을 주변 재질로 통일하며, 확인한 창과 문은 보호한다.

**크기 적용**으로 보정 결과를 채택한 뒤 색 통합과 블록 편집을 계속하거나 데이터팩을 저장할 수 있다. 크기를 바꾸기 전에 한 수동 편집은 **되돌리기**로 이전 격자와 함께 복원한다. 크기 조절에는 입력 GLB가 필요하다.

GLB 텍스처가 연결된 보정 결과에서는 **색 통합**을 사용할 수 있다. 강도를 고르고 **색 통합 미리보기**를 누르면 GLB의 표면 깊이와 색을 비교해 주변 재질로 합칠 작은 얼룩을 보여 준다. **강하게**는 더 큰 얼룩과 명암 차이를 허용한다. 창·현관, 검토한 외벽과 직접 수정한 블록은 보호한다. 적용한 결과는 되돌리거나 데이터팩으로 저장할 수 있다.

두 도구를 함께 사용할 때는 색 통합을 먼저 적용한 뒤 밝기를 조절하면 된다. 이미 밝기를 조절해 직접 변경한 블록은 이후 색 통합에서도 보호된다. [밝기·색 통합 비교](demo/material-editing-comparison.png)

기단을 맞출 때는 **아래** 화면에서 건물 범위를 드래그하고 **기단 Y**와 **본체 확인 Y**를 지정한다. 여기에 닿는 본체 열의 짧은 틈을 최대 세 칸까지 채운다. **기단 보정 미리보기**에서 청록색은 채울 칸, 주황색은 제거할 칸이다. 전경까지 정리할 때는 해당 옵션을 선택하고 계단과 단차를 화면에서 확인한 뒤 적용한다.

**블록 JSON 저장**과 **Java 데이터팩 저장**은 같은 편집본을 사용한다. **최하단을 Y=0으로 저장**을 고르면 저장 파일 전체를 최저 블록 높이만큼 옮긴다. 편집 상태는 탭을 새로고침하면 초기화된다.

## Minecraft Java Edition 26.3에 배치

웹에서 **구조물 이름**을 입력하고 **Java 데이터팩 저장**을 누르면 화면의 현재 편집본을 ZIP으로 내려받는다. 기본 이름은 `building`이다. 여러 건물을 같은 월드에 설치할 때는 건물별로 다른 이름을 사용한다. 저장한 블록 JSON을 변환할 때는 아래처럼 `--name`을 지정한다. 출력 폴더에 구조물 NBT와 데이터팩 ZIP이 생긴다.

```powershell
.\.venv\Scripts\python.exe -m photo2craft.cli export-java examples\gothic-mesh\java\blocks-edited.json --out outputs\runs\gothic-java --name gothic_house
```

1. `photo2craft-gothic_house.zip`을 압축 상태 그대로 월드의 `datapacks` 폴더에 넣는다. 기본 설치는 `%APPDATA%\.minecraft\saves\<월드 이름>\datapacks`다.
2. 명령 권한이 있는 월드에서 `/reload`를 실행하고 `/datapack list enabled`로 목록을 확인한다.
3. 빈 장소에서 `/place template photo2craft:gothic_house ~ ~ ~`로 놓는다. 동봉 ZIP의 배치 명령은 `/place template photo2craft:building ~ ~ ~`다. 내보내기는 블록이 있는 좌표만 포함하므로 빈 공간은 배치 장소의 기존 블록 상태를 따른다.

[동봉된 데이터팩](../examples/gothic-mesh/java/photo2craft-building.zip) · [Java 26.3 공식 변경 사항](https://www.minecraft.net/en-us/article/minecraft-java-edition-26-3)

[검증 기록](experiments.md) · [출처와 라이선스](references.md)
