# YOHO · You Only Hear Once

상담 녹음을 PC 안에서 음성 변환하고, 들으며 교정하는 무료 오프라인 데스크톱 앱입니다.

- 음성파일 불러오기, 기본 2명/자동 화자 구분, 앞부분부터 순차 변환 표시
- 변환과 동시에 여러 줄 교정, 구간 재생, 키보드 이동과 Ctrl+휠 확대
- 자동 저장·Ctrl+S, 동일 음성 작업 복원, 완료한 변환 구간부터 재개
- AI 결과와 사용자 수정본 비교·복원
- 연속 발화 합치기·화자별 번호를 지원하는 상담 축어록 TXT 출력

## 설치파일 다운로드 (Windows CPU / NVIDIA GPU)

[Windows NVIDIA GPU 다운로드](https://github.com/SungpilYum/YOHO/releases/tag/v0.11.0-windows.whisper-cuda.1) · [Windows CPU 다운로드](https://github.com/SungpilYum/YOHO/releases/tag/v0.11.0-windows.dual-model.1)

GPU 없는 PC는 CPU용, 지원되는 NVIDIA GPU가 있는 PC는 GPU용을 선택하세요. Python·Git·모델을 따로 설치하지 않아도 됩니다. 선택한 설치본의 EXE와 같은 이름으로 시작하는 BIN 파일을 **모두 같은 폴더에** 받은 뒤 EXE를 실행하세요. 두 설치본 중 하나만 설치하면 됩니다. 설치 후에는 인터넷 없이 작동합니다.

- 전사와 화자 연결 진행률을 별도로 표시합니다. 전사를 이어서 실행하면 저장된 진행률에서 시작하고, 이번 실행의 경과 시간을 표시합니다.
- 새 NVIDIA GPU 설치본은 Whisper CUDA를 지원합니다. 작업 중에는 실제 전사 모델과 실행 장치를 표시하고, 저장된 작업의 모델이 기본 설정과 다르면 이어서 실행하기 전에 확인합니다. 전사와 화자 분석이 끝나면 완료 알림을 표시합니다.
- 새 설치본에서 `설정 → 화면 배치 → 작은 화면`으로 여백과 버튼을 줄일 수 있습니다. 축어록 행 높이는 글자 크기와 줄 수에 맞춰 바뀝니다.
- 라이트/다크 모드와 모드별 AI·사용자 글자색을 저장할 수 있습니다.
- 중단·저장 후 `화자 분석`으로 완료된 음성 범위를 새로 일괄 분석합니다. 대화·비언어·직접 지정한 화자는 보존합니다.
- GPU용은 CUDA 12.8/PyTorch 2.11 실행 라이브러리를 포함합니다. NVIDIA Turing(7.5) 이상과 호환 드라이버가 필요하며, 지원 GPU가 없으면 CPU로 실행합니다. CPU와 저사양 PC에서는 오래 걸릴 수 있습니다.

## Mac Apple Silicon 다운로드

[Mac M1·M2 등 Apple Silicon용 다운로드](https://github.com/SungpilYum/YOHO/releases/tag/v0.11.0-macos.gpu.2)

macOS 14 이상용 미리보기입니다. 기본 MOSS 전사는 Apple GPU의 Metal/MPS를 우선 사용합니다. `.dmg`와 `.dmgpart`를 모두 같은 폴더에 받은 뒤 `.dmg`를 열고 YOHO를 Applications로 드래그합니다. Python·모델 별도 설치 없이 오프라인으로 작동합니다. 무료 ad-hoc 서명을 사용하며 Developer ID 서명·공증은 적용하지 않았습니다. [Mac 설치·최초 실행·GPU 비교 안내](docs/INSTALL-MACOS.md)를 참고하세요.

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

Windows 11 x64 및 GitHub Apple Silicon macOS 환경에서 검사합니다. 실제 M2 기기에서의 속도는 설치 안내의 벤치마크로 확인할 수 있습니다. Mac 소스 실행에는 arm64 Python으로 `python3.13 bootstrap.py run`을 사용합니다. Linux는 실험적 경로입니다.

자동 전사와 화자 구분에는 오류가 남을 수 있어 원음을 들으며 교정해야 합니다. 비언어 AI 추정은 선택 기능이며 기본 OFF입니다. 작업 파일에는 별도 암호화를 적용하지 않았고, 원본 오디오는 포함하지 않으므로 따로 보관하세요. CPU와 저사양 PC에서는 오래 걸릴 수 있습니다.

[사용 안내](docs/INSTALL-v0100.md) · [구조](docs/ARCHITECTURE.md) · [검증](docs/VALIDATION.md)

## 라이선스

YOHO 코드는 MIT 라이선스입니다. 사용하는 라이브러리와 모델에는 각각의 라이선스가 적용되며 고지 파일을 다운로드·빌드 결과에 포함합니다. `yoho/vendor/moss`의 원 저작권·라이선스는 유지합니다.
