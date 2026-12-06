# 고딕 주택 GLB 예제

American Gothic House의 사진, TRELLIS.2 GLB, 같은 GLB의 Clay 8장, 검토 기준과 보정 전후 블록을 동봉했다. 기본 웹 뷰어에서 **고딕 주택**을 열면 48×27×35 격자에 배치된 6,827블록을 볼 수 있다. [보정 전후 비교](../../docs/demo/gothic-latest-comparison.png)

## 저장된 입력으로 다시 만들기

저장소 루트의 PowerShell에서 실행한다.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
.\.venv\Scripts\python.exe -m photo2craft.cli serve
```

뷰어의 **고딕 주택**에서 **블록 변환**을 누르면 기본 크기인 최장변 48블록으로 변환한다. 동봉한 창·현관 검토 기준을 같은 GLB의 표면 깊이와 맞춰 적용해 6,827블록을 재현한다. API 키가 필요 없다. 이전 외벽 검토에 사용한 Gemini 응답은 별도 명령에서 재현할 수 있다. [로컬 뷰어](http://127.0.0.1:8000) · [저장된 검토 응답의 실행 방법](../../docs/usage.md#저장된-glb의-오프라인-변환과-비교)

## 편집본과 Java 파일

`java/blocks-edited.json`에는 48블록 저장본에서 블록 하나를 제거하고 지붕 블록 하나의 재질을 심층암 벽돌로 바꾼 6,826블록이 들어 있다. 동봉한 데이터팩 ZIP을 설치된 Java 26.3 구조물 로더로 읽어 모든 좌표와 재질이 편집 JSON과 일치함을 확인했다. [편집 JSON](java/blocks-edited.json) · [데이터팩 ZIP](java/photo2craft-building.zip)

ZIP을 Minecraft Java Edition 26.3 월드의 `datapacks` 폴더에 넣고 `/reload`를 실행한다. 빈 곳에서 `/place template photo2craft:building ~ ~ ~`로 배치한다. [블록 편집과 내보내기](../../docs/usage.md#웹-블록-편집)

## 출처

- 사진은 Ser Amantio di Nicolao의 CC0 1.0 촬영본을 축소해 사용했다. [사진과 라이선스](https://commons.wikimedia.org/wiki/File:American_Gothic_House_-_front_of_house.jpg)
- GLB와 Clay는 Microsoft TRELLIS.2 Space에서 이 사진으로 생성했다. 모델과 코드는 MIT로 배포된다. [모델](https://huggingface.co/microsoft/TRELLIS.2-4B) · [라이선스](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE)
- 사진·GLB 해시와 검토 모델을 기록했다. [출처 기록](source.json)
