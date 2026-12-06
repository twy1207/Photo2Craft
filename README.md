# Photo2Craft

Photo2Craft는 **건물 사진과 미리 생성한 GLB를 받아 Minecraft 건축물을 만드는 도구**다. GLB의 형상과 텍스처를 로컬에서 분석해 외곽·창·재질을 보정한다. 웹에서 원본 사진과 3D 결과를 비교하고, 블록을 편집해 Java Edition 26.3 데이터팩으로 저장할 수 있다. [공개 GitHub 저장소](https://github.com/twy1207/Photo2Craft)

초기에는 TRELLIS.2로 GLB를 자동 생성해 **사진 한 장**으로 시작했다. 2026년 12월 2일 공식 Space 업데이트 후 무료 ZeroGPU에서 프로젝트의 생성 요청이 거절되어, 제출 버전에서는 **사진과 미리 생성한 GLB**를 함께 입력한다. [입력 방식 변경 기록](#trellis2와-입력-방식-변경)

## 대표 데모 · 고딕 주택

### 입력 사진과 블록 결과

동봉한 American Gothic House의 사진과 GLB로 최장변 48블록의 **6,270블록** 건축물을 만들었다. 설치 후 이 예제의 변환·편집·내보내기는 API 키나 인터넷 연결 없이 실행할 수 있다. [동봉한 사진·GLB와 재현 방법](examples/gothic-mesh/README.md)

![American Gothic House 입력 사진과 최장변 48블록으로 보정한 최종 건축물의 3D 렌더](docs/demo/photo2craft-gothic-demo.png)

### 보정 전후

![고딕 주택 정면과 지붕의 GLB, 보정 전 블록, 보정 후 블록 비교](docs/demo/gothic-latest-comparison.png)

같은 GLB를 최장변 48블록으로 변환했을 때 **공통 자동 보정은 창 4곳**을 표시했다. 위 보정본은 **예제에 저장된 검토 기준**도 적용해 창 8곳과 현관 2곳을 표시했다. 지붕의 얼룩을 줄이고 현관 기둥의 재질도 정리했다. [검증 기록](docs/experiments.md#glb-변환과-웹-비교)

### 웹 뷰어와 블록 편집

입력 사진을 보며 GLB·보정 전·보정 후를 전환할 수 있다. 블록을 선택해 재질을 바꾸거나 건축물의 밝기·색 통합·크기를 조절한 뒤 **Java 데이터팩 저장**을 누른다. [웹 편집 방법](docs/usage.md#웹-블록-편집)

![고딕 주택의 입력 사진, 보정 후 3D 모델, 밝기·색 통합·크기 조절 도구가 보이는 실제 웹 뷰어](docs/demo/gothic-web-viewer.jpg)

### Minecraft Java Edition 실제 배치

내보낸 고딕 주택을 Minecraft 월드에 배치한 화면이다. 동봉 ZIP에는 6,270블록 보정본에서 블록 하나를 제거하고 지붕 블록 하나의 재질을 바꾼 **6,269블록 편집 예시**가 들어 있다. [동봉 데이터팩 ZIP](examples/gothic-mesh/java/photo2craft-building.zip) · [데이터팩 적용 방법](#minecraft-java-edition-263에-데이터팩-적용)

![Minecraft에 배치한 고딕 주택의 지붕과 현관 기둥](docs/demo/minecraft/gothic-house.webp)

## 변환과 보정

사진과 GLB 입력 → 블록 초안 생성 → 윤곽·창·현관·재질 보정과 내부 비우기 → 웹 편집 → Java 데이터팩 저장 → Minecraft 배치

1. **블록 초안 생성**에서 GLB 삼각형이 걸치는 칸을 블록으로 만들고, 표면 텍스처를 Minecraft 재질에 맞춘다. 뷰어의 **보정 전**은 이 초안이다.
2. **외곽 보정**에서 같은 GLB의 여러 방향 실루엣과 표면 깊이를 확인한다. 지붕과 벽의 단차를 줄이고, 지지 높이가 확인된 벽 하단에 기단을 채운다.
3. **창·재질 보정**에서 투명도와 외벽 대비, 표면 깊이로 확인한 창을 유리로 표시한다. 연결된 지붕·외벽과 반복 기둥은 색조와 질감을 비교해 재질을 통일한다.
4. **최종 정리**에서 GLB로 확인한 모서리를 다듬고, 외관에 가려진 내부 블록을 제거하며, 같은 면의 작은 명암 얼룩을 주변 재질로 통일한다.

사진은 원본 비교에 사용하며, 옆면과 뒷면도 같은 GLB로 변환한다. 새 사진·GLB에는 공통 자동 보정이 적용된다. 저장된 검토 기준이 있는 예제는 크기를 바꿀 때도 같은 GLB의 표면 깊이를 확인해 기준을 적용한다. 재질과 뒷면 품질은 GLB의 텍스처와 형태에 따라 달라지며, 텍스처가 없는 GLB에는 기본 흰 블록을 사용한다. [로컬 변환 가이드](docs/usage.md) · [검증 기록](docs/experiments.md)

### 내부 비우기

외관에 가려지고 외벽을 잇는 데 필요하지 않은 블록을 제거했다. 고딕 주택은 **504개**, 신규 주택 렌더는 **4,131개**, Ash Street School은 **531개**가 제거됐다. 아래는 건물별로 제거가 가장 많았던 높이의 수평 단면이다.

![고딕 주택, 신규 주택 렌더, Ash Street School의 수평 단면. 주황색은 제거된 내부 블록이다.](docs/demo/interior-cleanup-comparison.png)

### 밝기와 색 통합

편집 팔레트는 31종이다. **밝기 조절**은 전체나 선택 영역을 같은 재질 계열의 밝거나 어두운 블록으로 교체한다. **색 통합**은 GLB에서 같은 표면으로 확인한 작은 얼룩을 주변 재질로 통일한다. 고딕 주택의 밝기를 바꾸고, 학교 뒷면은 강한 색 통합으로 화면에 보이는 31칸을 바꿨다. [편집 검증 기록](docs/experiments.md#웹-편집과-색-통합)

![고딕 주택 정면의 밝기 조절과 Ash Street School 뒷면의 강한 색 통합 전후. 학교 뒷면에서 바뀐 31칸을 표시했다.](docs/demo/material-editing-comparison.png)

### TRELLIS.2와 입력 방식 변경

초기 Photo2Craft CLI는 Hugging Face의 공식 **Microsoft TRELLIS.2 API**로 입력 사진에서 GLB를 자동 생성했다. 공식 Space 업데이트 후인 2026년 12월 4일, 프로젝트의 512 해상도 생성 요청은 GPU 시간 360초를 요구해 무료 ZeroGPU 일일 한도인 300초를 넘겼다. 제출용 웹 뷰어는 미리 생성한 GLB를 받아 블록 변환부터 로컬에서 수행한다. [12월 2일 Space 업데이트](https://huggingface.co/spaces/microsoft/TRELLIS.2/commit/f345c5274b7c85fdd3ea3031033ec75ae5dd8284) · [ZeroGPU 무료 한도](https://huggingface.co/docs/hub/spaces-zerogpu#usage-tiers) · [프로젝트 실행 기록](docs/usage.md#선택-기능인-trellis2-glb-요청)

## 다른 건물의 결과

아래 세 건물은 작업 환경의 로컬 예제에서 변환하고 Minecraft에서 직접 촬영했다. 각 건물에서 확인한 보정 조건과 결과를 검증 기록에 정리했다. [예제별 검증 기록](docs/experiments.md#glb-변환과-웹-비교)

| 신규 주택 렌더 · 48블록 | Ash Street School · 64블록 | 리트벨트 슈뢰더 주택 · 64블록 |
| --- | --- | --- |
| ![Minecraft에 배치한 신규 주택의 유리창과 검은 지붕](docs/demo/minecraft/house-render.webp) | ![Minecraft에 배치한 Ash Street School의 벽돌 외벽과 탑](docs/demo/minecraft/ash-street-school.webp) | ![Minecraft에 배치한 슈뢰더 주택의 외벽과 발코니](docs/demo/minecraft/schroder-house.webp) |
| 자동 변환에서 정면 삼각창을 유리 18칸으로 표현했다. | 창 17곳과 현관을 적용해 12,183블록으로 만들었다. | 저장 보정본에서 검토한 기단 1,000열을 같은 높이에 맞췄다. [슈뢰더 기단 전후 비교](docs/demo/schroder-foundation-comparison.png) |

### Ash Street School 뒷벽 재질 보정

같은 GLB의 밝은 외벽에서 재질을 확인할 수 있었던 뒷벽 39칸에 벽돌색을 적용했다. 근거가 부족한 하단에는 어두운 색이 남아 있다.

![Ash Street School 정면과 뒷면의 GLB, 보정 전, 보정 후. 정면의 벽돌과 창을 살렸고 뒷벽 일부에 벽돌색을 복원했다.](docs/demo/ash-street-latest-comparison.png)

## 직접 실행하고 배치하기

### 실행과 편집

Windows와 Python 3.12 환경에서 저장소 루트의 PowerShell을 사용한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli serve
```

1. **고딕 주택**을 열고 입력 GLB·보정 전·보정 후를 네 방향에서 비교한다. **블록 변환**을 누르면 기본 크기로 다시 변환하며, 진행 상황과 결과는 알림창에 표시된다. [로컬 뷰어](http://127.0.0.1:8000) · [동봉한 사진과 GLB](examples/gothic-mesh/)
2. 새 건물은 **내 사진·GLB 열기**에서 같은 건물의 사진과 미리 생성한 GLB를 고른 뒤, 첫 변환의 최장변을 32·48·64블록 중에서 선택한다.
3. 변환 뒤 **블록 편집 → 크기 조절**에서 최장변을 16~96블록까지 입력하거나 ▲·▼로 1블록씩 조절한다. **새 크기 미리보기**는 원래 GLB를 새 격자로 변환하고 윤곽·창·문·재질 보정을 다시 적용한다. **크기 적용** 후 바로 내보낼 수 있고, **되돌리기**로 이전 크기와 편집을 복원할 수 있다. 재질·밝기·색 통합·기단을 편집한 결과는 블록 JSON이나 Java 데이터팩으로 저장한다. [편집과 재현 가이드](docs/usage.md#웹-블록-편집)

### Minecraft Java Edition 26.3에 데이터팩 적용

1. **Java 데이터팩 저장**으로 받은 ZIP 또는 동봉 ZIP을 압축 상태 그대로 월드의 `datapacks` 폴더에 넣는다. Windows 기본 경로는 `%APPDATA%\.minecraft\saves\<월드 이름>\datapacks`다. [동봉 데이터팩 ZIP](examples/gothic-mesh/java/photo2craft-building.zip)
2. 명령 사용 권한이 있는 월드에서 채팅창에 아래 명령을 순서대로 입력한다. `/datapack list enabled`에서 팩이 활성화됐는지 확인한다. `~ ~ ~`은 명령을 실행한 위치를 배치 시작점으로 사용한다. 플레이 중인 월드에서는 빈 공간에 배치한다. [데이터팩 목록 명령](https://minecraft.wiki/w/Commands/datapack) · [구조물 배치 명령](https://minecraft.wiki/w/Commands/place)

```mcfunction
/reload
/datapack list enabled
/place template photo2craft:building ~ ~ ~
```

#### 한 월드에 데이터팩 여러 개 넣기

내보낼 때 **구조물 이름**에 건물별로 다른 이름을 입력한다. 소문자 영문, 숫자, 밑줄, 하이픈으로 1~48자를 입력할 수 있다. 구조물 이름은 ZIP 파일과 배치 명령에 함께 반영된다.

| 구조물 이름 | ZIP 파일 | 배치 명령 예시 |
| --- | --- | --- |
| `gothic_house` | `photo2craft-gothic_house.zip` | `/place template photo2craft:gothic_house ~ ~ ~` |
| `ash_school` | `photo2craft-ash_school.zip` | `/place template photo2craft:ash_school 160 64 240` |

이미 받은 ZIP은 내부의 `data/photo2craft/structure/`에서 `.nbt` 파일 이름을 확인한다. 예를 들어 `ash_school.nbt`의 배치 ID는 `photo2craft:ash_school`이다. 여러 ZIP에 `building.nbt`가 있으면 각 건물을 서로 다른 이름으로 다시 내보낸다. ZIP만 가지고 있다면 복사본에서 내부 `.nbt` 파일을 건물마다 다른 이름으로 바꾼 뒤, 최상위에 `pack.mcmeta`와 `data/`가 오도록 압축한다. CLI에서는 `export-java`에 `--name gothic_house`처럼 지정할 수 있다. [상세 배치 방법](docs/usage.md#minecraft-java-edition-263에-배치) · [구조물 파일 경로](https://minecraft.wiki/w/Structure_file)

## 검증·출처·라이선스

### 동작 검증

- 동봉한 고딕 GLB를 현재 코드로 최장변 48블록에 맞춰 다시 변환했다. 결과는 **6,270블록**이며 창 8곳과 현관 2곳을 보정하고 가려진 내부 블록 504개를 제거했다.
- 동봉 데이터팩은 고딕 보정본에서 블록 하나를 제거하고 지붕 블록 하나의 재질을 바꾼 **6,269블록** 편집 예시다. Minecraft Java 26.3 구조물 로더로 읽어 좌우 방향과 전체 블록의 좌표·재질을 대조했다. [동봉 데이터팩 ZIP](examples/gothic-mesh/java/photo2craft-building.zip) · [검증 기록](docs/experiments.md#java-edition-263-내보내기)
- 자동 테스트 **127개**가 통과했다.

### 출처와 라이선스

**Photo2Craft 자체 코드는 MIT 라이선스로 배포한다.** 외부 코드·모델·사진에는 각 출처에 명시된 라이선스와 이용 조건이 적용된다. [Photo2Craft LICENSE](LICENSE) · [전체 참고자료와 라이선스](docs/references.md)

- **Three.js와 로더**는 웹 3D 표시에 사용하는 MIT 라이브러리다. 배포 원문과 파일별 출처를 동봉했다. [Three.js 저장소](https://github.com/mrdoob/three.js) · [동봉 라이선스](photo2craft/web/vendor/three/LICENSE) · [출처 기록](photo2craft/web/vendor/three/provenance.json)
- **Microsoft TRELLIS.2**는 사진에서 GLB를 생성하는 데 사용했다. 카메라 배치와 GLB 축 변환은 공식 코드의 구현을 참고했다. [모델](https://huggingface.co/microsoft/TRELLIS.2-4B) · [MIT 라이선스](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE) · [참고한 코드](docs/references.md#실행-의존성과-서비스)
- **고딕 주택 사진**은 Ser Amantio di Nicolao의 CC0 1.0 사진을 축소해 사용했다. [Wikimedia Commons 원본과 라이선스](https://commons.wikimedia.org/wiki/File:American_Gothic_House_-_front_of_house.jpg)
- **학교 예제**는 Carol M. Highsmith의 사진을 바탕으로 한 GLB에서 비교 이미지를 렌더링했다. 미국 의회도서관의 항목에는 알려진 공개 제한이 없다고 표시돼 있다. [Library of Congress 원본 기록](https://www.loc.gov/item/2017882400/)
