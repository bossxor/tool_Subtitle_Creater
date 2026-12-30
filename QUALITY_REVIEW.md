# 자막 생성기: 긴 대사와 동시 발화의 표시 품질

최초 검토 기준: `109b69f85cfdc6ab0efb590461114df9423ef185`.  
표시 분할·겹침 수정: `aac8751` (`core/writers.py` + `bench/writers_display_test.py`).  
주간 재확인: 2026-12-30.

| 검사항목 | 결과 | 관찰 |
|---|---|---|
| 기존 파일 검토·수정 | 통과 | `bench/subtitle_review_test.py`. SRT·ASS·SMI 수정, 동시 수정 감지, 원본 백업 포함 |
| 한글 인코딩 복구 | 통과(Linux) | `bench/encoding_fix_test.py`. 줄 끝 보존·반복 실행 통과. Windows 숨김 속성 검사는 Linux에서 건너뜀 |
| 긴 한글 대사 | 통과 | `build_display_cues`가 글자 상한을 넘는 대사를 연속 화면으로 나누고, 원문 글자를 버리지 않음. `bench/writers_display_test.py` |
| 가까운 시작 시각 | 통과 | 이후 cue 시작을 앞 cue 종료 뒤로 밀고, 화면마다 최소 표시 간격을 유지함. 같은 표시 테스트로 고정 |
| 빈 SMI 변환 안전성 | 통과 | 자막이 없는 SMI는 실패로 기록하고 원본을 지우지 않음. AI 검수 대상이 없으면 LLM 서버도 띄우지 않음. `bench/conversion_safety_test.py` |
| 빈 파일 인코딩 | 통과 | 내용이 없는 파일은 인코딩 수정 대상이 아니며 BOM만 넣지 않음. `bench/encoding_fix_test.py` |
| SMI 시간 역순 | 통과 | `SYNC` 시작 시각이 뒤섞여도 시작 순으로 정렬한 뒤 구간을 잡음. `bench/core_edge_test.py` |

**미검증:** Windows GUI, 실제 음성인식·번역 정확도, GPU·배포 실행 파일. 이번 통과는 해당 기능의 보증이 아니다.

**남은 개선 후보**
1. 기존 자막 검토 창에서 `wrap_lines`가 한 cue 안에 표시 줄 수 상한을 넘는 줄을 넣을 수 있다. 생성 파이프라인처럼 cue를 나누거나, 검토 UI에 초과량을 표시하면 좋다.
2. Windows에서 SRT/ASS 줄바꿈(`\r\n`) 왕복 검사를 개발 PC에서 정기적으로 돌린다.
3. 모델이 전혀 없는 깨끗한 PC에서 첫 실행 다운로드·GUI 흐름을 한 번 검증한다.
