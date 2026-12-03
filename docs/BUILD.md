# 소스에서 준비·실행·빌드

필수 준비는 **Git과 64비트 Python 3.13**입니다. Python과 패키지를 전역 환경에 덮어쓰지 않습니다. Windows 11 x64와 Apple Silicon macOS를 대상으로 합니다. Mac은 MOSS 전사에서 Apple Metal/MPS를 우선 사용하고, 무료 ad-hoc 서명으로 묶습니다. Linux는 실험적 경로입니다.

```powershell
git clone https://github.com/SungpilYum/YOHO.git
cd YOHO
py -3.13 bootstrap.py run
```

위 명령은 `.yoho-env/cpu`에 가상환경을 만들고 고정 의존성·핵심 모델을 다운로드한 뒤 SHA-256을 확인하고 앱을 실행합니다. Windows PowerShell에서는 `powershell -ExecutionPolicy Bypass -File .\yoho.ps1 run`도 사용할 수 있습니다. Mac에서는 arm64 Python으로 `python3.13 bootstrap.py run`을 사용합니다.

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

## Mac Apple Silicon 빌드와 배포

macOS 14 이상, Apple Silicon의 네이티브 arm64 Python 3.13을 사용합니다. Windows에서 교차 빌드하지 않습니다.

```bash
python3.13 bootstrap.py build --installer
.yoho-env/cpu/bin/python scripts/macos_release.py verify dist/releases-macos/YOHO-0.11.0-macOS-AppleSilicon.dmg
```

`dist/cpu/YOHO.app`에 모든 핵심 모델을 포함하고, `dist/releases-macos/`에 DMG·필요시 DMGPART 조각·SHA-256·설치 안내를 만듭니다. 각 배포 파일은 2GiB 미만입니다. 앱 번들에 고지 파일을 넣은 후 ad-hoc 재서명하고 엄격한 서명 검사를 합니다. 모델 원본과 임시 COLLECT 폴더를 중복 생성하지 않도록 앱 번들을 직접 구성합니다.

`.github/workflows/macos-release.yml`은 무료 표준 `macos-15` arm64 실행 환경에서 같은 과정을 실행합니다. 먼저 현재 커밋을 가리키는 `v0.11.0-macos.N` 태그를 push하고 Actions에서 해당 태그를 입력해 실행합니다. 회귀 검사, 읽기 전용 배포 이미지 안의 앱에서 실제 오프라인 변환·화자 분석·편집·재생·강제 종료 후 저장 복구를 통과해야 Mac 미리보기 Release를 게시합니다. Windows 최신 Release는 유지합니다. 큰 설치 파일은 Actions artifact에 중복 보관하지 않고 Releases로 보내고 작은 검증 보고서만 7일 보관합니다.

무료 실행 환경의 RAM·디스크 한도 안에서 진행합니다. 배포 검사에서 CPU 경로를 기본 확인하고, 호스트가 Metal을 노출하는 경우 동봉 앱의 MPS 벤치마크도 검증합니다. 실기기 MPS 시험과 Windows CUDA 비교에는 같은 음성으로 `python run_yoho.py --benchmark-moss <audio> <report.json> --device mps`를 실행합니다. Windows NVIDIA 환경의 장치 값은 `cuda`입니다. [Mac 설치 및 비교 안내](INSTALL-MACOS.md)

벤치마크는 오디오 읽기, 모델 준비, 전사와 화자 분석에 사용한 시간을 기록합니다. Whisper CUDA의 CPU 대비 비교는 `--model turbo --device cuda --compare-cpu`를 사용합니다. Apple Silicon용 Whisper MLX는 `YOHO_MAC_WHISPER_MLX=1`로 설치·빌드 범위에 포함하고 `--model turbo --device mlx --compare-cpu`로 비교합니다. GitHub의 `whisper_metal` 배포 옵션은 소스와 패키지 모두에서 실제 Metal 장치, 속도 향상, 전사 결과를 확인한 뒤에만 배포합니다.
