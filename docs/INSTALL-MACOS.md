# YOHO 0.12.1 · Mac Apple Silicon

Apple Silicon과 macOS 14 Sonoma 이상을 대상으로 합니다. 기본 MOSS MLX는 Apple GPU에서 전사와 화자 구분을 함께 수행합니다. faster-whisper는 대화와 시간만 기록하고 화자는 교정 화면에서 지정할 수 있습니다. 두 전사 모델은 설치본에 들어 있습니다.

## 다운로드와 설치

1. 같은 이름으로 시작하는 `.dmg`와 `.dmgpart` 파일을 **모두 같은 폴더**에 다운로드합니다. 파일 이름을 바꾸지 마세요. `.dmgpart`가 없는 경우 `.dmg`만 받습니다.
2. 첫 번째 `.dmg` 파일을 더블클릭합니다. `.dmgpart`는 직접 열지 않습니다.
3. 열린 창에서 `YOHO.app`을 `Applications` 폴더로 드래그합니다.
4. 복사가 끝나면 디스크 이미지를 추출하고 응용 프로그램의 YOHO를 실행합니다.

GitHub의 파일당 2GiB 제한에 맞춰 분할한 디스크 이미지입니다. Python·Git·모델·추가 압축 프로그램을 설치할 필요가 없고, 설치 후 음성 변환에는 인터넷이 필요 없습니다.

무료 ad-hoc 코드 서명을 사용하며 Apple Developer ID 서명·공증은 적용하지 않았습니다. 출처를 확인한 앱의 최초 실행이 차단되면 시스템 설정 → 개인정보 보호 및 보안에서 해당 앱의 실행 허용 항목을 확인하세요. 조직이 관리하는 Mac은 관리자 정책으로 실행이 제한될 수 있습니다. 안내: https://support.apple.com/ko-kr/102445

## 작업

음성 파일을 드래그한 뒤 MOSS의 화자 수(기본 2명, 자동 선택 가능)를 설정하고 시작합니다. 전사 중에는 처리 화면이 나오고 완료되면 축어록 전체가 열립니다. 더블클릭으로 구간을 듣고 수정하고, Enter/Shift+Enter로 아래/위 행, Tab/Shift+Tab으로 열을 이동합니다. ⌘+휠은 글자 크기, ⌘+S는 작업 저장, ⌘+Enter는 셀 안 줄바꿈입니다. Windows의 Ctrl 단축키는 Mac에서 Command(⌘)로 동작합니다.

작업은 사용자 계정의 `~/Library/Application Support/YOHO/` 아래에 자동 저장합니다. 원본 녹음은 별도로 보관하세요. 중단된 작업을 열면 저장된 대사, 화자와 사용자 수정이 바로 표시됩니다. 분할 전사는 원 하나로 구간 하나를 표시하며, `전사 이어서`를 선택하면 남은 구간의 원과 저장된 축어록이 함께 표시됩니다. 통째로 처리한 MOSS 작업이 도중에 끊기면 저장된 초안을 열고 새 작업에서 처음부터 전사할 수 있습니다.

AI 글과 사용자 수정 글의 색, 라이트·다크 모드는 설정에서 변경할 수 있습니다. 수정본이 있는 칸에는 AI와 황금 연필 버튼이 표시됩니다. 한 번 클릭하면 AI 원문이나 사용자 수정본으로 전환됩니다.

## 성능과 검증 범위

기본 MOSS에는 `안정 우선`과 `메모리 최대 활용` 설정이 있습니다. 가능한 경우 녹음을 통째로 처리하고, 메모리 여유가 부족하면 긴 구간으로 나눕니다. 구간 경계의 화자는 같은 발화로 확인될 때 연결하고, 애매한 곳은 확인 표시를 붙입니다.

GitHub의 Apple Silicon macOS 환경에서 회귀 검사와 배포 앱의 오프라인 음성 변환·재생·편집·저장 복구를 검사한 뒤 배포합니다. CI에서 Metal GPU를 사용할 수 있는 경우 실제 MOSS GPU 변환도 검사합니다. 배포 페이지의 `VALIDATION-MACOS.json`에서 `frozen_mps` 결과를 확인할 수 있습니다. 실제 M2 기기에서의 속도는 아래 방식으로 비교할 수 있습니다.

## GPU 속도 비교

[공개 16초 2인 대화 샘플](https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/a8055d6daef723a6a4ecf4de233708575bf4994f/1-two-speakers-en.wav)을 다운로드 폴더에 `1-two-speakers-en.wav`로 받으세요. 앱을 응용 프로그램에 복사한 후 터미널에서 실행합니다.

```bash
/Applications/YOHO.app/Contents/MacOS/YOHO --benchmark-moss ~/Downloads/1-two-speakers-en.wav ~/Desktop/yoho-m2.json --model moss-mlx --device mlx --compare-mps
```

보고서에는 같은 Mac에서 기존 MPS와 MLX를 비교한 첫 대사와 전체 시간, 사용 장치, 정밀도, 샘플 SHA-256이 들어갑니다. 축어록 본문은 보고서에 기록하지 않습니다. 요청한 GPU를 사용할 수 없으면 실패를 기록합니다.
