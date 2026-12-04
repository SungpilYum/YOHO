# YOHO · You Only Hear Once

상담 녹음을 PC 안에서 음성 변환하고, 들으며 교정하는 무료 오프라인 데스크톱 앱입니다.

- 음성파일 불러오기, MOSS 자동 화자 구분(기본 2명), 완료 후 축어록 표시
- 여러 줄 교정, 구간 재생, 키보드 이동과 Ctrl+휠 확대
- 자동 저장·Ctrl+S, 동일 음성 작업 복원, 완료한 변환 구간부터 재개
- AI 결과와 사용자 수정본 비교·복원
- 연속 발화 합치기·화자별 번호를 지원하는 상담 축어록 TXT 출력

## 설치파일 다운로드 (Windows CPU / NVIDIA GPU)

[Windows NVIDIA GPU 0.12.4 설치본](https://github.com/SungpilYum/YOHO/releases/tag/v0.12.4-windows-gpu.3) · [Windows CPU 0.12.4 설치본](https://github.com/SungpilYum/YOHO/releases/tag/v0.12.4-windows.3)

GPU 없는 PC는 CPU용, 지원되는 NVIDIA GPU가 있는 PC는 GPU용을 선택하세요. Python·Git·모델을 따로 설치하지 않아도 됩니다. 선택한 설치본의 EXE와 같은 이름으로 시작하는 BIN 파일을 **모두 같은 폴더에** 받은 뒤 EXE를 실행하세요. 두 설치본 중 하나만 설치하면 됩니다. 설치 후에는 인터넷 없이 작동합니다.

- MOSS가 전사와 화자 구분을 한 번에 처리합니다. faster-whisper는 대사와 시간을 기록하고 화자는 직접 지정할 수 있습니다.
- 설정에서 전사 모델을 바꾸면 모델 이름과 실행 장치를 보여주는 준비창이 열립니다.
- NVIDIA 설치본은 faster-whisper의 CUDA 실행을 지원합니다. 전사 중에는 처리 화면을 표시하고, 완료되면 축어록을 열고 알림을 보냅니다.
- 새 설치본에서 `설정 → 화면 배치 → 작은 화면`으로 여백과 버튼을 줄일 수 있습니다. 축어록 행 높이는 글자 크기와 줄 수에 맞춰 바뀝니다.
- 라이트/다크 모드와 모드별 AI·사용자 글자색을 저장할 수 있습니다.
- 전사 중 자동 저장합니다. 이전 작업을 열면 저장된 대사, 화자와 사용자 수정본이 바로 표시됩니다. 0.12.2의 **완료된 구간 보기**에서는 새로 저장된 구간이 계속 추가됩니다. 진행 화면에서 현재 실행 모델·장치와 처리 단계를 확인할 수 있습니다.
- 새 작업의 예상 화자 수는 2명입니다. MOSS는 이 값을 힌트로 사용합니다. 인원을 제한하려면 고급 설정의 **최대 인원 제한**을 켜세요.
- 한 구간으로 전사할 때는 MOSS 결과가 바로 열립니다. 분할 작업에서는 시작 화면 뒤 백그라운드에서 준비된 ERes2Net이 대표 발화로 구간 사이의 화자를 연결합니다. 개발자 모드의 **상세 결과**에서 분할 작업의 군집 분포와 교정 내역을 볼 수 있습니다.
- 화자와 대화의 확인 표시는 셀 오른쪽에 있습니다. 더블클릭 후 Enter로 한 줄을 확인하고 다음 줄로 이동합니다. 필요한 줄을 선택한 뒤 우클릭하면 **선택 구간 한국어로 다시 전사**를 실행할 수 있습니다.
- GPU용은 CUDA 12.8/PyTorch 2.11 실행 라이브러리를 포함합니다. NVIDIA Turing(7.5) 이상과 호환 드라이버가 필요하며, 지원 GPU가 없으면 CPU로 실행합니다. CPU와 저사양 PC에서는 오래 걸릴 수 있습니다.

## Mac Apple Silicon 다운로드

[Mac M1·M2 등 Apple Silicon용 다운로드](https://github.com/SungpilYum/YOHO/releases/tag/v0.12.4-macos.2)

macOS 14 이상용 미리보기입니다. 새 작업의 기본 모델은 MOSS Apple GPU (MLX)입니다. `.dmg`와 `.dmgpart`를 모두 같은 폴더에 받은 뒤 `.dmg`를 열고 YOHO를 Applications로 드래그합니다. Python·모델 별도 설치 없이 오프라인으로 작동합니다. 무료 ad-hoc 서명을 사용하며 Developer ID 서명·공증은 적용하지 않았습니다. [Mac 설치·최초 실행·GPU 비교 안내](docs/INSTALL-MACOS.md)를 참고하세요.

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
