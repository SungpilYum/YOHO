# 소스에서 준비·실행·빌드

필수 준비는 **Git과 64비트 Python 3.13**입니다. Python과 패키지를 전역 환경에 덮어쓰지 않습니다. Windows 11 x64에서 검증하며 macOS/Linux는 실기기 미검증입니다. Mac에는 CPU 경로만 있고 MPS 최적화·서명·공증은 포함하지 않습니다.

```powershell
git clone https://github.com/SungpilYum/YOHO.git
cd YOHO
py -3.13 bootstrap.py run
```

위 명령은 `.yoho-env/cpu`에 가상환경을 만들고 고정 의존성·핵심 모델을 다운로드한 뒤 SHA-256을 확인하고 앱을 실행합니다. Windows PowerShell에서는 `powershell -ExecutionPolicy Bypass -File .\yoho.ps1 run`도 사용할 수 있습니다. Mac의 실험적 경로는 `python3.13 bootstrap.py run`입니다.

## 명령

```powershell
# 준비만 하기: 패키지·모델 다운로드와 해시 검사
py -3.13 bootstrap.py setup

# 모델 다운로드 없이 단위·GUI 회귀 검사
py -3.13 bootstrap.py test

# 핵심 모델 검사 + 고정 공개 샘플로 실제 오프라인 전사·교정·재생·내보내기 검사
py -3.13 bootstrap.py verify --smoke

# 전체 준비·회귀 검사·포터블 프로그램 빌드
py -3.13 bootstrap.py build

# 전체 준비·검사·포터블 빌드·단일 Windows 설치 EXE 생성
py -3.13 bootstrap.py build --installer

# 별도 NVIDIA 환경 준비·GPU 포함 전체 설치 ZIP 생성
py -3.13 bootstrap.py build --backend nvidia --installer

# 선택 비언어 AI 모델 준비 + 별도 비언어 AI 설치팩 생성
py -3.13 bootstrap.py build --expressions --installer
```

NVIDIA 빌드 환경은 `.yoho-env/nvidia`로 분리하며 공식 PyTorch cu128 배포를 사용합니다. 실행 시 GPU를 사용하려면 호환되는 NVIDIA 드라이버가 필요합니다. CPU와 NVIDIA 빌드 모두 같은 고정 전사 모델을 사용합니다.

## 생성물과 다운로드

- 모델: `models/`. 기본 모델은 약 3.3GiB, 비언어 선택 모델은 추가 약 4GiB입니다.
- 개발 환경: `.yoho-env/cpu` 또는 `.yoho-env/nvidia`.
- 포터블 프로그램: `dist/cpu/YOHO` 또는 `dist/nvidia/YOHO`.
- Windows 설치본·GPU ZIP·체크섬: `dist/releases/`.
- 실제 전사 검사 결과: `build/verification/source-smoke.json` 및 같은 이름의 테스트 출력.

기본 환경 준비와 빌드에는 여유 디스크 20GB 이상을 권장합니다. NVIDIA/비언어 모델까지 준비하면 추가 공간이 필요합니다. 첫 준비·빌드에만 인터넷이 필요하며 모델 다운로드에 시간이 걸립니다. **완성된 프로그램 사용 중에는 모델 다운로드·외부 전사 서버 연결을 하지 않습니다.**

`models.lock.json`은 모델 리비전과 원본 파일 SHA-256의 기준입니다. 이미 파일이 있고 해시가 같으면 다시 다운로드하지 않습니다. 다운로드·설치 실패 시 명령을 다시 실행하면 됩니다. 해시 불일치는 오류로 중단하며 잘못 받은 파일을 정상으로 취급하지 않습니다.

Windows 설치파일 생성에 필요한 Inno Setup 7.1.1은 공식 배포본을 SHA-256으로 검증한 뒤 `.tools/InnoSetup`에 준비합니다. 이 작업은 `--installer`에서만 수행합니다. Inno Setup 자체의 라이선스 조건도 적용되므로 상업적 사용자는 해당 조건을 확인하세요. 생성된 YOHO 설치파일에는 코드 서명이 자동으로 적용되지 않습니다.

GPU 라이브러리까지 포함하면 단일 EXE 제한을 넘으므로, GPU 전체 설치는 EXE와 데이터 조각을 ZIP 하나로 묶습니다. ZIP을 모두 풀고 내부 Setup.exe를 실행하세요. 기본 CPU 설치 EXE는 하나의 파일입니다.

Git에는 코드·테스트·의존성 잠금·모델 해시·빌드 스크립트만 올립니다. 모델, 환경, 설치본, 녹음, 작업 데이터와 개발 PC의 내부 검증 산출물은 제외합니다.

## GitHub 다운로드 배포

GitHub Release는 파일 하나가 2GiB 미만이어야 하므로, 모델을 포함한 CPU 설치본은 EXE와 BIN 두 개로 나눕니다. 검증된 포터블 CPU 빌드 후 다음 명령으로 같은 내용의 분할 설치본을 만듭니다.

```powershell
& .tools/InnoSetup/ISCC.exe /DPackageRoot="$PWD/dist/cpu/YOHO" /Odist/github-cpu /FYOHO-0.11.0-Windows-CPU-Setup installer-github.iss
```

`dist/github-cpu`의 EXE·BIN을 모두 Release에 첨부합니다. 사용자는 세 파일을 같은 폴더에 내려받고 EXE를 실행하면 됩니다. 분할 배포에도 GPU 라이브러리나 별도 모델 다운로드는 필요하지 않습니다.

공개 GPU 릴리스는 `installer-github.iss`에 `/DGPUDistribution`을 추가해 EXE와 2GiB 미만의 BIN 조각으로 배포합니다. ZIP 없이 해당 이름의 EXE·BIN을 모두 같은 폴더에 내려받아 설치할 수 있습니다.
