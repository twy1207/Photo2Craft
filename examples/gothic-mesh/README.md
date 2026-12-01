# 고딕 주택 GLB 예제

American Gothic House의 사진, TRELLIS.2 GLB와 같은 생성의 Clay 8장, 공동 검토 응답, 보정 전후 블록이 들어 있다. 키 없이 기본 웹 뷰어에서 **고딕 주택 GLB 예제**를 선택한다. [보정 비교](windows-preview.jpg)

## 저장된 입력으로 다시 만들기

저장소 루트의 PowerShell에서 실행한다. `outputs/gothic-glb-replay`는 새 폴더를 쓴다.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[mesh]"
New-Item -ItemType Directory -Force outputs | Out-Null
Copy-Item -LiteralPath examples\gothic-mesh -Destination outputs\gothic-glb-replay -Recurse
.\.venv\Scripts\python.exe -m photo2craft.cli finish-mesh-review outputs\gothic-glb-replay --facade-review --window-view 2 --window-view 1
.\.venv\Scripts\python.exe -m photo2craft.cli serve --mesh-result outputs\gothic-glb-replay\result
```

저장한 실제 Gemini 결정과 입력 파일 해시를 사용한다. 최장변은 48블록이고 결과는 48×27×35 격자의 6,913블록이다.

## 편집본과 Java 파일

`java/blocks-edited.json`은 브라우저에서 한 블록을 제거하고 저장한 6,912블록 예제다. 이 편집본을 Java 26.3의 블록 상태 형식으로 내보낸 [데이터팩 ZIP](java/photo2craft-building.zip)과 [구조물 NBT](java/building.nbt)를 동봉했다. 설치된 26.3의 구조물 로더로 ZIP을 읽어 모든 좌표와 재질이 편집본과 일치함을 확인했다.

ZIP을 Minecraft Java Edition 26.3 테스트 월드의 `datapacks` 폴더에 넣고 `/reload`를 실행한다. 이전 ZIP으로 시험했다면 수정본으로 교체한다. 빈 곳에서 `/place template photo2craft:building ~ ~ ~`로 배치한다. 수정본의 실제 게임 배치는 사용자 확인 단계다.

## 출처

- 사진은 Ser Amantio di Nicolao의 CC0 1.0 촬영본을 축소해 사용했다. [사진과 라이선스](https://commons.wikimedia.org/wiki/File:American_Gothic_House_-_front_of_house.jpg)
- GLB와 Clay는 Microsoft TRELLIS.2 Space에서 이 사진으로 생성했다. 모델과 코드는 MIT로 배포된다. [모델](https://huggingface.co/microsoft/TRELLIS.2-4B) · [라이선스](https://github.com/microsoft/TRELLIS.2/blob/main/LICENSE)
- 사진·GLB 해시와 검토 모델을 기록했다. [출처 기록](source.json)
