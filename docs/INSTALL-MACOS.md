# YOHO 0.11.0 · Mac Apple Silicon

M1·M2·M3·M4 등 Apple Silicon Mac, macOS 14 Sonoma 이상을 대상으로 합니다. 기존 MOSS·Whisper·화자 구분 모델과 편집 기능을 포함합니다. 기본 **MOSS 전사는 Apple GPU의 Metal/MPS를 자동으로 사용**하고, 음성 구간 탐지와 별도 화자 분석은 CPU에서 실행합니다. MPS가 지원되지 않거나 복구 가능한 GPU 오류가 나면 CPU를 사용하며, 완료한 구간은 저장됩니다. 선택 AI 비언어 모델은 별도입니다.

## 다운로드와 설치

1. 같은 이름으로 시작하는 `.dmg`와 `.dmgpart` 파일을 **모두 같은 폴더**에 다운로드합니다. 파일 이름을 바꾸지 마세요. `.dmgpart`가 없는 경우 `.dmg`만 받습니다.
2. 첫 번째 `.dmg` 파일을 더블클릭합니다. `.dmgpart`는 직접 열지 않습니다.
3. 열린 창에서 `YOHO.app`을 `Applications` 폴더로 드래그합니다.
4. 복사가 끝나면 디스크 이미지를 추출하고 응용 프로그램의 YOHO를 실행합니다.

GitHub의 파일당 2GiB 제한에 맞춰 분할한 디스크 이미지입니다. Python·Git·모델·추가 압축 프로그램을 설치할 필요가 없고, 설치 후 음성 변환에는 인터넷이 필요 없습니다.

무료 ad-hoc 코드 서명을 사용하며 Apple Developer ID 서명·공증은 적용하지 않았습니다. 출처를 확인한 앱의 최초 실행이 차단되면 시스템 설정 → 개인정보 보호 및 보안에서 해당 앱의 실행 허용 항목을 확인하세요. 조직이 관리하는 Mac은 관리자 정책으로 실행이 제한될 수 있습니다. 안내: https://support.apple.com/ko-kr/102445

## 작업

음성 파일을 드래그한 뒤 인원(기본 2명, 자동 선택 가능)을 설정하고 시작합니다. 앞부분부터 결과가 나오면 변환 중에도 교정할 수 있습니다. 더블클릭으로 구간을 듣고 수정하고, Enter/Shift+Enter로 아래/위 행, Tab/Shift+Tab으로 열을 이동합니다. ⌘+휠은 글자 크기, ⌘+S는 작업 저장, ⌘+Enter는 셀 안 줄바꿈입니다. Windows의 Ctrl 단축키는 Mac에서 Command(⌘)로 동작합니다.

작업은 사용자 계정의 `~/Library/Application Support/YOHO/` 아래에 자동 저장합니다. 원본 녹음은 작업 파일에 포함하지 않으므로 별도 보관하세요. 같은 녹음을 다시 넣으면 기존 작업 목록에서 복원하고, 중단된 변환은 전사 이어서로 재개합니다. 원본을 이동한 경우에도 파일 내용이 같으면 매칭합니다. 내보내기는 별도의 축어록 TXT입니다.

AI 글과 사용자 수정 글의 색, 라이트·다크 모드는 설정에서 변경할 수 있습니다. 수정본이 있는 칸에는 AI와 황금 연필 버튼이 항상 표시됩니다. 각각 한 번 클릭하면 AI 원문이나 사용자 수정본으로 전환됩니다. 화자 분석은 중단·저장 후 완료된 음성 범위에 대해 다시 실행할 수 있습니다.

## 성능과 검증 범위

변환 상태에 `GPU (Apple Metal)`이 나오면 MOSS가 Apple GPU를 사용 중입니다. `CPU` 또는 CPU로 이어서 처리한다는 문구가 나오면 CPU에서 계산합니다. 앱은 첫 구간 복구에 전체 화자 분석을 기다리지 않고 완료된 대사부터 표시합니다. 전체 화자 연결은 별도로 마무리합니다.

GitHub의 Apple Silicon macOS 환경에서 회귀 검사와 배포 앱의 오프라인 음성 변환·재생·편집·저장 복구를 검사한 뒤 배포합니다. CI에서 Metal GPU를 사용할 수 있는 경우 실제 MOSS GPU 변환도 검사합니다. 배포 페이지의 `VALIDATION-MACOS.json`에서 `frozen_mps` 결과를 확인할 수 있습니다. 실제 M2 기기에서의 속도는 아래 방식으로 비교할 수 있습니다.

## GPU 속도 비교

[공개 16초 2인 대화 샘플](https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/a8055d6daef723a6a4ecf4de233708575bf4994f/1-two-speakers-en.wav)을 다운로드 폴더에 `1-two-speakers-en.wav`로 받으세요. 앱을 응용 프로그램에 복사한 후 터미널에서 실행합니다.

```bash
/Applications/YOHO.app/Contents/MacOS/YOHO --benchmark-moss ~/Downloads/1-two-speakers-en.wav ~/Desktop/yoho-m2.json --device mps
```

같은 명령에서 `--device cpu`와 다른 결과 파일명을 지정하면 같은 Mac의 CPU 실행과 비교할 수 있습니다. 보고서에는 사용 장치·정밀도·샘플 SHA-256·첫 실행과 모델 재사용 시의 첫 대사 및 전체 시간이 들어갑니다. 축어록 본문은 보고서에 기록하지 않습니다. 요청한 GPU를 사용할 수 없으면 실패를 기록하므로 CPU 결과가 GPU 결과로 표시되지 않습니다.
