# Photo2Craft

건물 사진과 미리 생성한 GLB를 입력하면, Photo2Craft가 **GLB의 형상과 텍스처를 로컬에서 분석해 Minecraft 건축물로 변환하고 보정한다.** 사진은 원본 비교에 사용한다. 웹에서 뾰족한 창이나 가는 현관 기둥의 보정 전후를 비교하고, 블록을 편집해 Java Edition 26.3 데이터팩으로 저장할 수 있다. [공개 GitHub 저장소](https://github.com/twy1207/Photo2Craft)

Photo2Craft의 변환 엔진은 GLB의 삼각형을 블록 격자로 옮긴 뒤, 여러 방향의 깊이와 텍스처를 함께 사용해 창·현관·모서리를 보정한다. 외벽과 지붕을 유지하면서 가려진 내부 블록을 제거해, 게임에서 내부를 직접 꾸밀 수 있는 건축물을 만든다.

![American Gothic House 입력 사진과 최장변 48블록으로 보정한 최종 건축물의 3D 렌더](docs/demo/photo2craft-gothic-demo.png)

## Minecraft Java Edition 실제 배치

Photo2Craft에서 내보낸 네 데이터팩을 Minecraft 월드에 배치하고 직접 촬영한 화면이다. [데이터팩 적용 방법](#minecraft-java-edition-263에-데이터팩-적용)

| 고딕 주택 · 48블록 | 신규 주택 렌더 · 48블록 |
| --- | --- |
| ![Minecraft에 배치한 고딕 주택의 지붕과 현관 기둥](docs/demo/minecraft/gothic-house.webp) | ![Minecraft에 배치한 신규 주택의 유리창과 검은 지붕](docs/demo/minecraft/house-render.webp) |

| Ash Street School · 64블록 | 리트벨트 슈뢰더 주택 · 64블록 |
| --- | --- |
| ![Minecraft에 배치한 Ash Street School의 벽돌 외벽과 탑](docs/demo/minecraft/ash-street-school.webp) | ![Minecraft에 배치한 슈뢰더 주택의 외벽과 발코니](docs/demo/minecraft/schroder-house.webp) |

## 결과 미리 보기

### 고딕 주택 · 최장변 48블록

동봉한 **6,270블록** 보정본이다. 검토한 창 8곳과 현관 2곳을 표시하고, 현관 기둥과 지붕의 재질을 정리했다. 같은 방향에서 GLB와 블록 보정 전후를 비교할 수 있다.

![고딕 주택 정면과 지붕의 GLB, 보정 전 블록, 보정 후 블록 비교](docs/demo/gothic-latest-comparison.png)

### 내부 비우기

외관에 가려지고 외벽을 잇는 데 필요하지 않은 블록을 제거했다. 고딕 주택은 **504개**, 신규 주택 렌더는 **4,131개**, Ash Street School은 **531개**가 제거됐다. 아래는 건물별로 제거가 가장 많았던 높이의 수평 단면이다.

![고딕 주택, 신규 주택 렌더, Ash Street School의 수평 단면. 주황색은 제거된 내부 블록이다.](docs/demo/interior-cleanup-comparison.png)

### Ash Street School · 최장변 64블록

창 17곳과 현관을 적용한 **12,183블록** 결과다. 어두운 뒷면은 같은 GLB의 밝은 외벽에서 재질을 확인할 수 있었던 39칸에 벽돌색을 적용했다. 근거가 부족한 하단은 어두운 색이 남아 있다.

![Ash Street School 정면과 뒷면의 GLB, 보정 전, 보정 후. 정면의 벽돌과 창을 살렸고 뒷벽 일부에 벽돌색을 복원했다.](docs/demo/ash-street-latest-comparison.png)

신규 주택 렌더의 48블록 자동 변환에서는 정면 삼각창을 유리 18칸으로 표현했다. 슈뢰더 주택의 저장 보정본에서는 검토한 기단 1,000열을 같은 높이에 맞췄다. [슈뢰더 기단 전후 비교](docs/demo/schroder-foundation-comparison.png)

### 웹에서 밝기와 색 통합 조절

편집 팔레트는 31종이다. **밝기 조절**에서 전체나 선택 영역의 블록을 같은 재질 계열의 밝거나 어두운 블록으로 교체한다. **색 통합**에서는 강도를 고르고, GLB에서 같은 표면으로 확인한 작은 얼룩을 주변 재질로 통일한다. 아래는 실제 편집 결과의 정면과 뒷면이다. [편집 방법](docs/usage.md#웹-블록-편집)

![고딕 주택 정면의 밝기 조절과 Ash Street School 뒷면의 강한 색 통합 전후. 학교 뒷면에서 바뀐 31칸을 표시했다.](docs/demo/material-editing-comparison.png)

## 변환과 보정

1. GLB 삼각형이 걸치는 칸을 블록으로 만들고, 각 칸의 표면 텍스처를 Minecraft 재질에 맞춘다. 뷰어의 **보정 전**은 이 초안이다.
2. 같은 GLB의 여러 방향 실루엣과 표면 깊이로 외곽을 확인한다. 지붕과 벽의 단차를 줄이고, 벽 하단의 지지 높이가 확인된 곳에 기단을 채운다.
3. 창은 투명도와 외벽 대비, 표면 깊이를 확인해 유리로 표시한다. 연결된 지붕·외벽과 반복 기둥은 색조와 질감을 비교해 재질을 통일한다. 예제별 검토 기준은 같은 GLB를 새 크기로 변환할 때 표면 깊이를 다시 확인해 적용한다.
4. GLB에서 확인한 모서리를 다듬고 외관에 가려진 내부 블록을 제거한다. 같은 면의 작은 명암 얼룩은 주변 재질로 통일한다.

새 사진·GLB 업로드에도 공통 자동 보정이 적용된다. 예제 목록에서 변환하면 저장된 검토 기준도 함께 사용한다. 같은 고딕 GLB의 48블록 비교에서 공통 자동 보정은 창 4곳, 검토 기준을 함께 적용한 변환은 창 8곳을 표시했다. 기본 변환의 재질과 뒷면 품질은 GLB에 담긴 텍스처와 형태에 따라 달라진다. 텍스처가 없는 GLB는 기본 흰 블록으로 표시한다. [로컬 변환과 편집 가이드](docs/usage.md) · [검증 기록](docs/experiments.md)

## 실행과 편집

Windows와 Python 3.12 환경에서 저장소 루트의 PowerShell을 사용한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli serve
```

1. **고딕 주택**을 열면 최장변 48블록의 6,270블록 동봉 결과가 표시된다. 입력 GLB, 보정 전, 보정 후를 전환하고 네 방향에서 비교한다. **블록 변환**을 누르면 건물의 기본 크기로 다시 변환하며, 진행 상황과 결과를 알림창에서 볼 수 있다. [로컬 뷰어](http://127.0.0.1:8000) · [동봉한 사진과 GLB](examples/gothic-mesh/)
2. 변환 후 **블록 편집 → 크기 조절**에서 최장변을 16~96블록 사이로 입력한다. ▲·▼로 1블록씩 조절할 수 있다. **새 크기 미리보기**를 누르면 같은 GLB를 다시 블록으로 변환하고, 윤곽·창·문·재질 보정을 새 격자에 적용한다. **크기 적용** 후에는 바로 내보낼 수 있으며, **되돌리기**로 이전 크기와 편집을 복원할 수 있다. 재질, 밝기, 색 통합, 기단도 조절할 수 있으며, 편집본은 블록 JSON 또는 **Java 데이터팩 저장**으로 내보낸다.

초기에는 건물 사진 한 장으로 변환을 시작할 수 있었다. Photo2Craft의 CLI가 Hugging Face의 공식 **Microsoft TRELLIS.2 API**로 사진에서 GLB를 생성했고, 이 GLB를 Minecraft 블록으로 변환했다. 2026년 12월 2일 공식 Space 업데이트 이후, 프로젝트에서 확인한 GLB 생성 요청은 GPU 시간 360초를 요구해 무료 ZeroGPU 한도인 300초를 초과했고 생성이 거절됐다. [12월 2일 Space 업데이트](https://huggingface.co/spaces/microsoft/TRELLIS.2/commit/f345c5274b7c85fdd3ea3031033ec75ae5dd8284) · [ZeroGPU 무료 한도](https://huggingface.co/docs/hub/spaces-zerogpu#usage-tiers) · [실행 기록과 CLI 안내](docs/usage.md#선택-기능인-trellis2-glb-요청)

현재 새 건물을 변환하려면 웹 뷰어의 **내 사진·GLB 열기**에서 같은 건물의 사진과 미리 생성한 GLB를 선택하고, 첫 변환의 최장변을 32·48·64블록 중에서 고른다. 동봉한 고딕 주택 예제에는 두 파일이 모두 들어 있어 설치 후 API 키나 인터넷 연결 없이 변환·편집·내보내기까지 실행할 수 있다.

저장소의 `photo2craft/`에 변환 코드와 웹 뷰어가 있고, `examples/gothic-mesh/`에 독립 실행용 예제가 있다. 학교와 슈뢰더의 비교 이미지는 이 README에서 볼 수 있다. 신규 주택을 포함한 다른 로컬 예제의 결과는 검증 기록에 정리했다. [동봉 예제 안내](examples/gothic-mesh/README.md) · [검증 기록](docs/experiments.md)

## Minecraft Java Edition 26.3에 데이터팩 적용

1. **Java 데이터팩 저장**으로 받은 ZIP 또는 동봉 ZIP을 압축 상태 그대로 월드의 `datapacks` 폴더에 넣는다. Windows 기본 경로는 `%APPDATA%\.minecraft\saves\<월드 이름>\datapacks`다. [동봉 데이터팩 ZIP](examples/gothic-mesh/java/photo2craft-building.zip)
2. 명령 사용 권한이 있는 월드에서 채팅창에 아래 명령을 순서대로 입력한다. `/datapack list enabled`에서 팩이 활성화됐는지 확인한다. `~ ~ ~`은 명령을 실행한 위치를 배치 시작점으로 사용한다. 플레이 중인 월드에서는 빈 공간에 배치한다. [데이터팩 목록 명령](https://minecraft.wiki/w/Commands/datapack) · [구조물 배치 명령](https://minecraft.wiki/w/Commands/place)

```mcfunction
/reload
/datapack list enabled
/place template photo2craft:building ~ ~ ~
```

### 한 월드에 데이터팩 여러 개 넣기

내보낼 때 **구조물 이름**에 건물별로 다른 이름을 입력한다. 소문자 영문, 숫자, 밑줄, 하이픈으로 1~48자를 입력할 수 있다. 구조물 이름은 ZIP 파일과 배치 명령에 함께 반영된다.

| 구조물 이름 | ZIP 파일 | 배치 명령 예시 |
| --- | --- | --- |
| `gothic_house` | `photo2craft-gothic_house.zip` | `/place template photo2craft:gothic_house ~ ~ ~` |
| `ash_school` | `photo2craft-ash_school.zip` | `/place template photo2craft:ash_school 160 64 240` |

이미 받은 ZIP은 내부의 `data/photo2craft/structure/`에서 `.nbt` 파일 이름을 확인한다. 예를 들어 `ash_school.nbt`의 배치 ID는 `photo2craft:ash_school`이다. 여러 ZIP에 `building.nbt`가 있으면 각 건물을 서로 다른 이름으로 다시 내보낸다. ZIP만 가지고 있다면 복사본에서 내부 `.nbt` 파일을 건물마다 다른 이름으로 바꾼 뒤, 최상위에 `pack.mcmeta`와 `data/`가 오도록 압축한다. CLI에서는 `export-java`에 `--name gothic_house`처럼 지정할 수 있다. [상세 배치 방법](docs/usage.md#minecraft-java-edition-263에-배치) · [구조물 파일 경로](https://minecraft.wiki/w/Structure_file)

## 동작 검증

- 동봉한 고딕 GLB를 현재 코드로 최장변 48블록에 맞춰 다시 변환했다. 결과는 **6,270블록**이며 창 8곳과 현관 2곳을 보정하고 가려진 내부 블록 504개를 제거했다.
- 동봉 데이터팩은 고딕 보정본에서 블록 하나를 제거하고 지붕 블록 하나의 재질을 바꾼 **6,269블록** 편집 예시다. Minecraft Java 26.3 구조물 로더로 읽어 좌우 방향과 전체 블록의 좌표·재질을 대조했다. [동봉 데이터팩 ZIP](examples/gothic-mesh/java/photo2craft-building.zip) · [검증 기록](docs/experiments.md#java-edition-263-내보내기)
- 자동 테스트 **127개**가 통과했다.

## 출처와 라이선스

**Photo2Craft 자체 코드는 MIT 라이선스로 배포한다.** 외부 코드·모델·사진에는 각 출처에 명시된 라이선스와 이용 조건이 적용된다. [Photo2Craft LICENSE](LICENSE) · [전체 참고자료와 라이선스](docs/references.md)

- **Three.js와 로더**는 웹 3D 표시에 사용하는 MIT 라이브러리다. 배포 원문과 파일별 출처를 동봉했다. [Three.js 저장소](https://github.com/mrdoob/three.js) · [동봉 라이선스](photo2craft/web/vendor/three/LICENSE) · [출처 기록](photo2craft/web/vendor/three/provenance.json)
- **Microsoft TRELLIS.2**는 사진에서 GLB를 생성하는 데 사용했다. 카메라 배치와 GLB 축 변환은 공식 코드의 구현을 참고했다. [모델](https://huggingface.co/microsoft/TRELLIS.2-4B) · [MIT 라이선스](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE) · [참고한 코드](docs/references.md#실행-의존성과-서비스)
- **고딕 주택 사진**은 Ser Amantio di Nicolao의 CC0 1.0 사진을 축소해 사용했다. [Wikimedia Commons 원본과 라이선스](https://commons.wikimedia.org/wiki/File:American_Gothic_House_-_front_of_house.jpg)
- **학교 예제**는 Carol M. Highsmith의 사진을 바탕으로 한 GLB에서 비교 이미지를 렌더링했다. 미국 의회도서관의 항목에는 알려진 공개 제한이 없다고 표시돼 있다. [Library of Congress 원본 기록](https://www.loc.gov/item/2017882400/)
