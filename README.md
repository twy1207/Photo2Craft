# Photo2Craft

건물 사진과 그 사진에서 생성한 GLB를 Minecraft 블록으로 변환한다. 사진과 보정 전후를 웹에서 비교하고, 블록을 편집한 뒤 Java Edition 26.3 데이터팩으로 저장할 수 있다.

## 결과 미리 보기

### 고딕 주택 창문 보정

원본 사진에서 찾은 창의 윤곽을 GLB의 6방향 정투영으로 확인한 벽에 맞췄다. 박공, 현관, 옆벽의 창 4곳을 블록 격자에 옮긴 별도 실험이다.

![고딕 주택 원본 사진에서 표시한 창 윤곽과 블록 보정 전후](docs/demo/gothic-window-comparison.png)

### 웹 블록 편집과 Java 내보내기

정면·후면 등 6방향에서 겉면이나 단면을 고르고, 영역을 드래그해 블록을 제거하거나 재질을 바꾼다. 최장변을 32·48·64블록으로 바꿔 변환할 수 있다.

![고딕 주택 사진과 웹 편집기의 블록 단면 및 저장 버튼](docs/demo/gothic-web-editor.png)

동봉 고딕 예제는 보정 후 6,913블록이다. 웹에서 한 블록을 제거한 6,912블록 편집본을 Java 26.3 데이터팩으로 내보냈고, 게임의 구조물 로더로 좌표와 재질이 편집본과 일치함을 확인했다. [예제와 편집본](examples/gothic-mesh/README.md) · [검증 기록](docs/experiments.md#java-edition-263-내보내기)

### 슈뢰더 주택 기단 보정

아래쪽 정투영과 원본 사진으로 건물 하단을 확인하고, 선택한 기단 1,000열을 Y=3에 맞췄다. 아래 그림의 초록색이 같은 높이에 맞춘 범위다.

![슈뢰더 주택의 기단 수평 보정 전후와 아래에서 본 접촉 높이 비교](docs/demo/schroder-foundation-comparison.png)

## 키 없이 웹 데모 실행

Windows와 Python 3.12 기준이다. 저장소 루트에서 실행한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli serve
```

[로컬 뷰어](http://127.0.0.1:8000)에서 **고딕 주택 GLB 예제**를 선택한다. 원본 사진과 미리 생성한 GLB, 보정 전후 블록이 동봉돼 있다. 자신의 입력을 쓰려면 **내 사진·GLB 열기**에서 같은 건물의 사진과 GLB를 선택한다. 기본 변환·편집·내보내기는 설치 후 로컬에서 실행된다.

## 변환과 보정

1. GLB의 표면을 블록 격자로 옮기고 텍스처를 Minecraft 재질로 매칭한다.
2. 사진 기반 검토에서는 창 윤곽을 사진에서 찾고, GLB의 6방향 정투영을 기준으로 벽 위치를 맞춘다. 아래쪽 정투영으로 확인한 기단 범위를 수평으로 보정한다.
3. 웹 편집본을 블록 JSON이나 Java 26.3 데이터팩으로 저장한다. [Java 배치 방법](docs/usage.md#minecraft-java-edition-263에-배치)

공식 TRELLIS.2의 새 GLB 요청은 선택 기능이다. 2026년 12월 4일 테스트에서는 해상도 512 요청에 필요한 360초가 무료 한도 300초를 넘겨 거절됐다. 동봉한 GLB나 이미 확보한 GLB로 변환과 편집을 실행할 수 있다.

[설치·CLI·저장 응답 재현](docs/usage.md) · [실험과 검증](docs/experiments.md) · [출처와 라이선스](docs/references.md)
