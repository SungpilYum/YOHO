# 구조

- `yoho/app.py`, `correction.py`, `theme.py`: 로컬 Qt 화면, 여러 줄 교정·재생·선택 위치 유지.
- `engine.py`, `moss.py`, `runtime.py`: 고정 모델과 CPU/CUDA 실행. 추론 시 로컬 파일만 읽습니다.
- `transcription_process.py`, `speaker_process.py`: 무거운 전사·화자 처리를 GUI에서 분리.
- `resume.py`, `workspace.py`, `workspace_io.py`, `workspace_ui.py`: 구간 진행 상황, 디스크 우선 결과, 자동 저장, 동일 음성 SHA-256 매칭·재개.
- `revisions.py`, `revision_ui.py`: AI/사용자 수정 대안, 화면에 보이는 셀의 한 번 클릭 전환, 출처 색상.
- `domain.py`: 문서·구간 데이터와 상담 축어록/TXT/SRT/CSV 출력.
- `columns.py`: 얇게 접는 열과 제목 우클릭 복원, 숨긴 열을 건너뛰는 교정 이동.
- `bootstrap.py`: 개발 환경·모델 준비·검사·실행·빌드 자동화. 온라인 준비 기능은 앱의 오프라인 추론과 구분합니다.

모델 버전은 코드에 고정하고, 실제 파일은 Git에 넣지 않습니다. `models.lock.json`이 준비 파일의 해시 기준입니다. 라이브러리 고지와 모델 라이선스는 빌드 결과에 포함합니다. 원음·축어록을 자동 업로드하지 않습니다.

프로젝트 사본은 v5, 내부 작업은 v2이며 이전 형식을 읽을 수 있습니다. 기존 버전에서 이미 덮어쓴 AI 원문은 소급 복구하지 않습니다. 재전사 경계가 달라 이전 수정과 확실하게 연결하지 못한 행은 확인 대상으로 보존합니다. 자동 저장 직전의 입력·아직 완료하지 않은 계산까지의 무손실을 보장하지는 않습니다.

- `progress.py`, `job_panel.py`: 완료 구간 합집합·무음 구간 구분, 이번 실행의 새 작업만 측정하는 보수적 시간 추정.
- `speaker_update.py`: 중단 후 완료 범위의 일괄 화자 재분석·작업 프로세스 격리·사용자 지정 보호. 부분 화자 결과는 전체 녹음용 캐시로 재사용하지 않습니다.
- `theme.py`, `preferences.py`, `dialogs.py`: 라이트/다크 및 사용자 지정 글자색 저장.
