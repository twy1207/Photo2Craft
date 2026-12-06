# 출처와 라이선스

Photo2Craft 자체 코드는 MIT 라이선스로 배포한다. 저작권 표기는 `Copyright (c) 2026 twy1207`이다. 외부 코드·모델·사진에는 아래에 기록된 출처별 라이선스와 이용 조건이 적용된다. [Photo2Craft LICENSE](../LICENSE)

## 실행 의존성과 서비스

| 항목 | 역할 | 출처·라이선스 |
|---|---|---|
| Pillow 13.0.0 | 사진 처리와 비교 PNG | [Pillow](https://github.com/python-pillow/Pillow), [MIT-CMU](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| Pydantic 2.14.3 | 계획 구조와 관계 검증 | [Pydantic](https://github.com/pydantic/pydantic), [MIT](https://github.com/pydantic/pydantic/blob/main/LICENSE) |
| pytest 9.2.0 | 최소 회귀 검증, 개발 의존성 | [pytest](https://github.com/pytest-dev/pytest), MIT |
| Three.js 0.187.0 | 입력 GLB와 블록 3D 렌더링, GLTFLoader·OrbitControls | [공식 저장소](https://github.com/mrdoob/three.js), MIT. 원문 [LICENSE](../photo2craft/web/vendor/three/LICENSE) 동봉 |
| Gradio Client 2.7.2 | TRELLIS.2 전처리·GLB 생성 호출과 파일 다운로드 | [Gradio Python Client](https://www.gradio.app/docs/python-client/client), Apache-2.0 |
| Hugging Face Hub 2.4.0 | 로컬 토큰과 ZeroGPU 무료 잔량 조회 | [공식 Python 클라이언트](https://github.com/huggingface/huggingface_hub), Apache-2.0 |
| TRELLIS.2 Space | 사진 전처리와 GLB 생성, 동봉된 Clay 이미지의 출처 | [Space 소스](https://huggingface.co/spaces/microsoft/TRELLIS.2/blob/main/app.py), [코드 라이선스 MIT](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE), [모델 카드 MIT](https://huggingface.co/microsoft/TRELLIS.2-4B) |
| NumPy 2.5.5 | 삼각형과 블록의 교차 계산, Clay 실루엣 비교 | [공식 저장소](https://github.com/numpy/numpy), [BSD-3-Clause](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| trimesh 5.2.2 | GLB 삼각형과 장면 좌표 읽기 | [공식 저장소와 MIT 라이선스](https://github.com/mikedh/trimesh) |

Three.js 파일과 MIT 라이선스는 npm 배포본에서 가져왔다. 버전, 원본 URL과 파일별 해시는 동봉된 기록에서 확인할 수 있다. [Three.js 출처 기록](../photo2craft/web/vendor/three/provenance.json)

Clay 시점을 맞출 때 공식 TRELLIS.2 코드의 카메라 배치와 GLB 축 변환을 참고했다. [카메라 배치](https://github.com/microsoft/TRELLIS.2/blob/main/trellis2/utils/render_utils.py#L93-L99) · [GLB 축 변환](https://github.com/microsoft/TRELLIS.2/blob/main/o-voxel/o_voxel/postprocess.py#L297-L306)

## 실험 도구

| 항목 | 역할 | 출처·라이선스 |
|---|---|---|
| Gemini API | 초기 건축 계획과 사진 기반 창·외벽 검토 실험 | [실험 재현 기록](experiments.md#이전-사진-검토-실험), [구조화 출력](https://aistudio.google.com/docs/structured-output), [약관](https://ai.google.dev/gemini-api/terms) |
| rembg 2.0.88 | 슈뢰더 사진의 로컬 배경 제거 비교 | [rembg MIT](https://github.com/danielgatis/rembg/blob/main/LICENSE.txt), [U²-Net 원본 코드 Apache-2.0](https://github.com/xuebinqin/U-2-Net/blob/master/LICENSE), [BiRefNet Lite 모델 카드 MIT](https://huggingface.co/ZhengPeng7/BiRefNet_lite) |

## 사진

| 사례 | 촬영자 | 출처·라이선스 |
|---|---|---|
| American Gothic House | Ser Amantio di Nicolao | [원본 페이지](https://commons.wikimedia.org/wiki/File:American_Gothic_House_-_front_of_house.jpg), CC0-1.0 |
| Rietveld-Schröderhuis | Luctor | [원본 페이지](https://commons.wikimedia.org/wiki/File:Rietveld-Schr%C3%B6derhuis.jpg), Public domain / PD-self |
| Ash Street School · 로컬 예제 | Carol M. Highsmith | [미국 의회도서관](https://www.loc.gov/item/2017882400/). 기관 기록상 알려진 공개 제한 없음 |

동봉한 고딕과 슈뢰더 사진의 URL, 변경 사항, 해시는 각 출처 파일에 기록했다. 두 사진은 보존 브랜치 `codex/prototype-v0`의 축소본을 사용했다. 축소본은 최대 1280px JPEG이며 EXIF를 제거했다. [고딕 GLB 예제 출처](../examples/gothic-mesh/source.json) · [고딕 계획 예제 출처](../examples/gothic/source.json) · [슈뢰더 사진 출처](../examples/schroder/source.json)

Ash Street School과 신규 주택 렌더의 입력 이미지 및 생성 기록은 로컬 작업 폴더의 `.local/archive/inputs`에 있다. 신규 주택 렌더의 입력 사진은 출처와 재배포 조건이 확인되지 않아 로컬 예제로 사용한다.

초기 조사 자료는 Git 이력에 있다. [과거 출처와 참고 목록](https://github.com/twy1207/Photo2Craft/blob/2760722cdd59c4be2fe0a3cd1a469eb73f9bb2ec/REFERENCES.md)

## 게임 내보내기와 동봉 예제

- 웹 편집 팔레트 31종 중 추가 재질 13종의 대표 색은 설치된 Java Edition 26.3 기본 리소스 팩의 텍스처에서 RGB 채널별 중앙값을 구했다. 블록 ID와 대표 색상 수치를 비교 이미지에도 사용했다. [편집 팔레트](../photo2craft/edit_materials.py) · [Minecraft Java Edition 26.3](https://www.minecraft.net/en-us/article/minecraft-java-edition-26-3)
- Java Edition 26.3의 데이터팩 버전, `pack.mcmeta` 형식과 블록 상태의 `id` 필드를 공식 변경 사항에서 확인했다. 설치된 26.3 JAR의 동봉 NBT를 대조하고 같은 JAR의 구조물 로더로 내보낸 ZIP을 검증했다. [26.3 변경 사항](https://www.minecraft.net/en-us/article/minecraft-java-edition-26-3) · [팩 메타데이터 형식](https://www.minecraft.net/en-us/article/minecraft-snapshot-25w31a)
- 고딕 주택 예제는 CC0 사진과 이 사진에서 생성한 TRELLIS.2 GLB·Clay, 저장된 외벽 판정, 변환한 블록과 Java 파일로 구성했다. [동봉 예제 출처](../examples/gothic-mesh/source.json)

### 추가 건물의 블록 결과와 데이터팩

보정 결과 JSON은 각 로컬 GLB를 Photo2Craft로 변환해 얻은 블록 좌표와 재질 ID를 담고 있다. 게임 데모용 ZIP은 각 사례를 Minecraft Java Edition 26.3에 배치할 수 있도록 별도로 내보낸 결과다. 입력 이미지 출처는 위의 [사진](#사진) 항목에 정리했다.

| 건물 | 저장 보정본 | 게임 데모용 데이터팩 |
| --- | --- | --- |
| 신규 주택 렌더 | [9,836블록 JSON](../examples/house-render/blocks.json) | [5,594블록 ZIP](../examples/house-render/java/photo2craft-house_render.zip) |
| Ash Street School | [12,183블록 JSON](../examples/ash-street/blocks.json) | [11,607블록 ZIP](../examples/ash-street/java/photo2craft-ash_school.zip) |
| 리트벨트 슈뢰더 주택 | [20,226블록 JSON](../examples/schroder/blocks.json) | [15,805블록 ZIP](../examples/schroder/java/photo2craft-schroder_house.zip) |
