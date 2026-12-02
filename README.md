# YOHO · You Only Hear Once

상담 녹음을 PC 안에서 전사하고, 들으며 교정하는 무료 오프라인 데스크톱 앱입니다.

- 음성파일 불러오기, 기본 2명/자동 화자 구분, 앞부분부터 순차 전사 표시
- 전사와 동시에 여러 줄 교정, 구간 재생, 키보드 이동과 Ctrl+휠 확대
- 자동 저장·Ctrl+S, 동일 음성 작업 복원, 완료한 전사 구간부터 재개
- AI 결과와 사용자 수정본 비교·복원
- 연속 발화 합치기·화자별 번호를 지원하는 상담 축어록 TXT 출력

## 설치파일 다운로드 (Windows CPU)

[Windows CPU 설치본 다운로드](https://github.com/SungpilYum/YOHO/releases/tag/v0.10.0)

GPU 없는 Windows x64 PC에서도 사용할 수 있습니다. Python·Git·모델을 따로 설치하지 않아도 됩니다. GitHub 파일 크기 제한으로 설치 EXE와 데이터 BIN 두 개를 **모두 같은 폴더에** 받은 뒤 EXE를 실행하세요. 설치 후에는 인터넷 없이 작동합니다. CPU에서는 긴 녹음의 전사에 시간이 걸릴 수 있습니다.

## 소스에서 바로 실행

**Git과 64비트 Python 3.13**을 준비한 뒤 실행하세요.

```powershell
git clone https://github.com/SungpilYum/YOHO.git
cd YOHO
py -3.13 bootstrap.py run
```

명령 하나로 이 저장소 안에 격리된 환경을 만들고 필요한 패키지와 고정 모델을 다운로드·검사한 뒤 실행합니다. 모델·환경·설치파일·녹음은 Git에 포함하지 않습니다. 준비 이후 앱은 인터넷 없이 동작합니다.

```powershell
py -3.13 bootstrap.py test                 # 모델 없이 회귀 검사
py -3.13 bootstrap.py verify --smoke       # 실제 오프라인 전사·교정 검사
py -3.13 bootstrap.py build --installer    # 기본 Windows 설치 EXE 생성
```

설치파일은 `dist/releases/`에 생성됩니다. NVIDIA 환경과 선택 비언어 AI 모델은 옵션으로 준비할 수 있습니다. [전체 명령과 빌드 안내](docs/BUILD.md)를 참고하세요.

## 지원과 주의사항

Windows 11 x64와 Python 3.13에서 검증합니다. macOS/Linux 경로는 실험적이며 실기기 검증·Mac GPU 최적화·서명·공증은 아직 수행하지 않았습니다. Mac에서는 `python3.13 bootstrap.py run`을 사용합니다.

자동 전사와 화자 구분에는 오류가 남을 수 있어 원음을 들으며 교정해야 합니다. 비언어 AI 추정은 선택 기능이며 기본 OFF입니다. 작업 파일에는 별도 암호화를 적용하지 않았고, 원본 오디오는 포함하지 않으므로 따로 보관하세요. CPU와 저사양 PC에서는 오래 걸릴 수 있습니다.

[사용 안내](docs/INSTALL-v0100.md) · [구조](docs/ARCHITECTURE.md) · [검증](docs/VALIDATION.md)

## 라이선스

YOHO 코드는 MIT 라이선스입니다. 사용하는 라이브러리와 모델에는 각각의 라이선스가 적용되며 고지 파일을 다운로드·빌드 결과에 포함합니다. `yoho/vendor/moss`의 원 저작권·라이선스는 유지합니다.
