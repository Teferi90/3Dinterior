# 내 Windows PC에서 지금까지 만든 기능 확인하기

이 문서는 개발자가 아니어도 Windows PC에서 **도면 해석기(①)** 와 **장면 조립기(④)** 를 직접 돌려 보고 결과를 확인할 수 있도록 순서대로 적은 안내입니다. 명령은 모두 **PowerShell**에 복사해 붙여 넣으면 됩니다.

> 지금 확인할 수 있는 것 (4주차 기준)
> - 도면(DXF·DWG) → 장면 명세(JSON) + 해석 보고서(HTML)
> - 장면 명세 → Blender 파일(.blend) + 위에서 본 미리보기 그림(PNG), 카메라 시점 미리보기
> - 바닥재·타일·페인트를 샘플 사진으로 등록해 실제 무늬 크기로 깔기 (무료)
> - 이 PC의 그래픽 카드로 투시도 만들기 (NVIDIA RTX, 무료)
> - 자동 테스트 (단위 테스트, Blender 테스트)
>
> 아직 안 되는 것: 비교 이미지, 웹 화면. 사진→3D 가구는 프로그램은 준비됐지만 Tripo 계정이 있어야 합니다. 그래서 등록하지 않은 마감은 임시 단색, 가구는 회색 상자로 보입니다.

## 0. 필요한 것 한눈에 보기

| 설치할 것 | 왜 필요한가 | 필수 여부 |
|---|---|---|
| Git for Windows | 코드 받기 (ZIP으로 받으면 생략 가능) | 권장 |
| Python 3.13 (64비트) | 해석기·조립기 실행 | 필수 |
| Blender 5.2 LTS | 3D 장면·미리보기 만들기, .blend 열어 보기 | 필수 (조립기 확인 시) |
| ODA File Converter | DWG를 DXF로 바꾸기 | 실제 DWG 도면을 쓸 때만 |

디스크 여유는 약 3GB 있으면 충분합니다.

## 1. 프로그램 설치

### 1-1. Python 3.13

1. https://www.python.org/downloads/windows/ 에서 **Python 3.13.x – Windows installer (64-bit)** 를 받습니다.
2. 설치 첫 화면 아래의 **"Add python.exe to PATH"** 에 꼭 체크하고 **Install Now** 를 누릅니다.
3. 확인: 시작 메뉴에서 **PowerShell**을 열고 아래를 입력합니다. `Python 3.13.x`가 나오면 성공입니다.

   ```powershell
   python --version
   ```

### 1-2. Git for Windows (권장)

1. https://git-scm.com/download/win 에서 받아 기본 설정 그대로 설치합니다.
2. 확인: 새 PowerShell 창에서 `git --version`

### 1-3. Blender 5.2 LTS

1. https://www.blender.org/download/lts/ 에서 **Blender 5.2 LTS – Windows Installer** 를 받아 기본 설정으로 설치합니다.
2. 설치 위치는 **바꾸지 말고 기본값**(`C:\Program Files\Blender Foundation\Blender 5.2\`)으로 두세요. 그러면 시스템이 Blender를 알아서 찾습니다.

### 1-4. ODA File Converter (실제 DWG 도면을 쓸 때만)

1. https://www.opendesign.com/guestfiles/oda_file_converter 에서 **Windows 64-bit** 버전을 받아 설치합니다 (무료).
2. 설치 위치는 **기본값**(`C:\Program Files\ODA\ODAFileConverter 버전번호\`)으로 두세요. 시스템이 가장 새 버전을 알아서 찾습니다.

## 2. 코드 받기

1~3주차 코드와 Windows 보완이 모두 `main` 브랜치에 있습니다. `main`만 받으면 됩니다.

### 방법 A. Git으로 받기 (권장, 나중에 새 코드 받기 쉬움)

```powershell
cd $HOME
git clone https://github.com/teferi90/3dinterior.git
cd 3dinterior
```

저장소가 비공개라 처음에 GitHub 로그인 창이 뜹니다. 로그인하면 됩니다.

나중에 새 코드를 받을 때:

```powershell
cd $HOME\3dinterior
git pull
```

예전에 `claude/project-thread-…` 브랜치를 받아 두었다면 한 번만 이렇게 `main`으로 바꿉니다. 3주차에 새 라이브러리가 추가되어 설치도 다시 합니다.

```powershell
cd $HOME\3dinterior
git fetch
git switch main
git pull
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### 방법 B. ZIP으로 받기

1. 브라우저에서 GitHub에 로그인하고 https://github.com/teferi90/3dinterior 를 엽니다.
2. 초록색 **Code** 버튼 → **Download ZIP**.
3. 압축을 `C:\Users\<내 이름>\3dinterior` 에 풉니다 (폴더 안에 바로 `README.md`, `src` 가 보여야 합니다).
4. PowerShell에서 `cd $HOME\3dinterior`

> 아래 명령은 모두 **`3dinterior` 폴더 안에서** 실행합니다.

## 3. 처음 한 번만 하는 준비

### 3-1. PowerShell 스크립트 실행 허용 (한 번만)

가상 환경을 켜는 스크립트가 막히지 않도록 내 계정에만 허용합니다.

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

물어보면 `Y` 를 입력합니다.

### 3-2. 가상 환경 만들고 프로그램 설치

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

성공하면 줄 맨 앞에 `(.venv)` 가 붙습니다. **새 PowerShell 창을 열 때마다** `cd $HOME\3dinterior` 후 `.\.venv\Scripts\Activate.ps1` 를 다시 실행해야 합니다.

확인:

```powershell
interior3d --help
```

### 3-3. Blender·ODA 위치 (기본 위치에 설치했다면 건너뜀)

Blender와 ODA File Converter를 **설치 프로그램의 기본 위치**(`C:\Program Files\Blender Foundation\...`, `C:\Program Files\ODA\...`)에 설치했다면 시스템이 알아서 찾습니다. **설정 파일을 만들 필요가 없습니다.**

다른 곳(예: D 드라이브)에 설치했을 때만 아래처럼 설정 파일을 새로 만듭니다.

1. 메모장으로 새 설정 파일을 엽니다. "새 파일을 만드시겠습니까?"라고 물으면 **예**를 누릅니다.

   ```powershell
   notepad config\settings.toml
   ```

2. 아래 세 줄을 **그대로 붙여 넣은 뒤**, 작은따옴표 **안의 경로만** 내 PC 경로로 바꾸고 저장합니다. 필요 없는 줄은 지워도 됩니다.

   ```toml
   [paths]
   blender_bin = 'D:\Blender\blender.exe'
   oda_converter = 'D:\ODA\ODAFileConverter 26.10.0\ODAFileConverter.exe'
   ```

지킬 것:

- 경로는 **작은따옴표(')** 로 한 번만 감쌉니다. 큰따옴표(")를 쓰거나 따옴표를 빼면 오류가 납니다.
- `settings.example.toml` 을 통째로 복사해 고치지 마세요. 그 파일의 `oda_converter = ""` 같은 줄 뒤에 경로를 덧붙이면 오류가 납니다. 위 세 줄만 있으면 나머지 값은 자동으로 기본값을 씁니다.
- 파일 탐색기에서 실행 파일을 **Shift + 오른쪽 클릭 → "경로로 복사"** 하면 경로를 정확히 얻을 수 있습니다. 붙여 넣으면 큰따옴표가 같이 붙으니, 그 큰따옴표를 작은따옴표로 바꿔 주세요.
- 설정 파일에 오류가 있으면 명령 실행 때 **몇 번째 줄이 왜 틀렸는지와 고칠 방법**이 한국어로 나옵니다. 단위 테스트는 이 파일과 상관없이 돌아갑니다.
- `config\settings.toml` 은 Git에 올라가지 않는 내 PC 전용 파일입니다. 이 설정 파일 편집은 개발 단계 확인용이고, 실제 디자이너 작업에서는 운영 화면에서 처리하도록 만들 예정입니다.

## 4. 자동 테스트 돌려 보기

### 4-1. 단위 테스트 (약 15초, 무료)

```powershell
python -m pytest
```

마지막 줄에 `NNN passed, 1 skipped` 처럼 **failed 가 없으면** 정상입니다.

모듈 하나만: `python -m pytest tests\unit\plan_parser` (해석기), `python -m pytest tests\unit\scene_builder` (조립기).

### 4-2. Blender 테스트 (선택, 1분 안팎)

Blender 안의 Python에 이 프로젝트를 한 번 설치해야 합니다. `C:\Program Files` 아래를 고치므로 **PowerShell을 "관리자 권한으로 실행"** 해서 아래를 실행합니다.

```powershell
cd $HOME\3dinterior
$bpy = "C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe"
& $bpy -m ensurepip
& $bpy -m pip install -e .
```

그다음 (관리자 창이 아니어도 됨):

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --background --factory-startup --python-exit-code 1 --python tests\blender\run_tests.py
```

마지막에 `0 failed` 가 나오면 정상입니다.

> `pytest -m live` 는 실제 유료 API를 부르는 테스트라 실행하지 마세요 (지금은 해당 테스트도 없습니다).

## 5. 시험용 도면으로 해석기·조립기 돌려 보기

### 5-0. 먼저 알아 둘 것: 명령 세 개와 파일 위치

지금 쓸 수 있는 명령은 세 개이고, **앞 명령의 결과 파일이 다음 명령의 입력**이 됩니다.

```
도면 파일(.dwg/.dxf) ──parse──▶ 장면 명세(.scene.json) + 보고서(.report.html)
                                      │
                                      ├──assemble──▶ 3D 파일(.blend) + 위에서 본 그림(.png)
                                      └──preview───▶ 카메라 시점 그림(.png)
```

| 명령 | 하는 일 | 쓰는 법 |
|---|---|---|
| `interior3d parse` | **도면 해석기(①)**. 도면을 읽어 벽·문·창·실·가구·마감을 찾고, 그 결과를 "장면 명세"(3D를 만들기 위한 설계 자료, JSON 파일)와 사람이 읽는 보고서(HTML)로 저장합니다. | `interior3d parse "도면 파일 경로"` |
| `interior3d assemble` | **장면 조립기(④)**. parse가 만든 장면 명세를 Blender에 넘겨 실제 3D 장면을 만들고 .blend 파일로 저장합니다. `--preview` 를 붙이면 천장을 걷어 내고 위에서 내려다본 그림(PNG)도 만듭니다. Blender 창은 뜨지 않고 뒤에서 돌아갑니다. | `interior3d assemble "장면 명세 경로" --preview` |
| `interior3d preview` | 장면 명세로 **도면에 있는 카메라 시점**의 그림만 만듭니다. | `interior3d preview "장면 명세 경로" --camera CAM-01` |

파일 위치 규칙:

- **도면 파일은 아무 폴더에 있어도 됩니다.** 바탕화면, 문서, USB, 회사 공유 폴더 모두 괜찮습니다. 명령 뒤에 그 파일의 **전체 경로**를 적으면 됩니다.
- **결과 파일은 도면과 같은 폴더에 생깁니다.** 도면이 `D:\도면\현대.dwg` 이면 `D:\도면\현대.scene.json`, `D:\도면\현대.report.html` 이 생기고, assemble 결과는 그 옆 `blend\`, `renders\` 폴더에 생깁니다.
- **도면 하나에 폴더 하나**를 쓰세요. assemble 결과 파일 이름이 `rev-0000.blend` 처럼 도면과 상관없이 정해지므로, 한 폴더에서 도면 두 개를 조립하면 먼저 만든 결과를 덮어씁니다.
- 경로에 **띄어쓰기나 한글**이 있으면 경로 전체를 **큰따옴표(")** 로 감쌉니다. 항상 감싸 두면 실수가 없습니다.
- 명령은 PowerShell이 **어느 폴더에 있든** 됩니다. 다만 줄 앞에 `(.venv)` 가 보여야 합니다 (없으면 `cd $HOME\3dinterior` 후 `.\.venv\Scripts\Activate.ps1`).

경로를 쉽게 얻는 법: 파일 탐색기에서 도면 파일을 **오른쪽 클릭 → "경로로 복사"** (Windows 10은 **Shift + 오른쪽 클릭**) 하면 큰따옴표로 감싼 전체 경로가 복사됩니다. PowerShell에 `interior3d parse ` 까지 치고 한 칸 띈 뒤 **마우스 오른쪽 클릭**(또는 Ctrl+V)으로 붙여 넣으면 됩니다.

### 5-1. 시험 도면을 작업 폴더에 복사

시험 도면 17개는 저장소의 `testdata\synthetic\dxf\` 에 있습니다 (`c01_box_room.dxf` ~ `c17_names_from_elevation.dxf`). 저장소 파일과 섞이지 않게 **문서 폴더 아래 작업 폴더**로 복사해서 씁니다. 아래는 2실짜리 시험 도면 c02 예시입니다.

```powershell
New-Item -ItemType Directory -Force "$HOME\Documents\3d-test\c02" | Out-Null
Copy-Item "$HOME\3dinterior\testdata\synthetic\dxf\c02_two_rooms.dxf" "$HOME\Documents\3d-test\c02\"
```

`$HOME` 은 `C:\Users\<내 이름>` 을 뜻합니다. 파일 탐색기에서 **문서 → 3d-test → c02** 폴더를 열어 두면 결과 파일이 생기는 것을 바로 볼 수 있습니다.

### 5-2. 도면 해석 (parse)

```powershell
interior3d parse "$HOME\Documents\3d-test\c02\c02_two_rooms.dxf"
```

몇 초 뒤 이렇게 나옵니다:

```
벽 5, 문 2, 창 1, 실 2 (경고 5건, 오류 0건)
장면 명세: C:\Users\<내 이름>\Documents\3d-test\c02\c02_two_rooms.scene.json
보고서: C:\Users\<내 이름>\Documents\3d-test\c02\c02_two_rooms.report.html
```

- 첫 줄은 찾은 개수입니다. **오류 0건**이면 다음 단계로 갈 수 있습니다. 경고는 "확인해 보세요" 수준이라 있어도 진행됩니다.
- 보고서를 엽니다 (브라우저로 열립니다). 파일 탐색기에서 `.report.html` 을 더블클릭해도 됩니다.

  ```powershell
  start "$HOME\Documents\3d-test\c02\c02_two_rooms.report.html"
  ```

  보고서에는 **찾은 벽·문·창·실을 겹쳐 그린 평면 그림**, **경고 목록**(무엇을 못 읽었는지, 도면 어디인지), 실 목록(이름, 면적, 바닥·벽 마감, 천장고), 입면도 목록, 평면 후보 표가 있습니다.

### 5-3. 3D 장면 만들기 + 위에서 본 그림 (assemble)

parse가 만든 **`.scene.json` 파일**을 넣습니다 (도면 파일이 아닙니다).

```powershell
interior3d assemble "$HOME\Documents\3d-test\c02\c02_two_rooms.scene.json" --preview
```

화면 예시:

```
객체 16개, 조립 0.1초
.blend: C:\Users\<내 이름>\Documents\3d-test\c02\blend\rev-0000.blend
미리보기 overview: C:\Users\<내 이름>\Documents\3d-test\c02\renders\rev-0000\preview_overview.png (1.6초)
```

결과 열기:

```powershell
start "$HOME\Documents\3d-test\c02\renders\rev-0000\preview_overview.png"
start "$HOME\Documents\3d-test\c02\blend\rev-0000.blend"
```

- PNG는 천장을 걷어 내고 위에서 내려다본 그림입니다. 등록하지 않은 마감은 임시 단색, 가구는 회색 상자입니다. 이때 `[SCENE-010]`, `[SCENE-011]` 경고가 함께 나오는데 정상입니다.
- `.blend` 는 Blender가 열립니다. 마우스 가운데 버튼 드래그로 돌려 볼 수 있고, 오른쪽 위 목록(Outliner)에서 `W-001`(벽), `R-001`(실), `D-001`(문) 같은 이름으로 객체를 찾을 수 있습니다. 이 이름은 보고서의 id와 같습니다.
- `--preview` 를 빼면 .blend만 만들고 그림은 만들지 않습니다.

### 5-4. 카메라 시점 그림 (preview)

도면에 시점(카메라) 기호가 있으면 그 자리에서 본 그림을 만듭니다. 카메라 이름은 `.scene.json` 파일을 메모장으로 열어 `"cameras"` 부분을 보면 `CAM-01`, `CAM-02` 처럼 나옵니다 (c02에는 둘 다 있습니다). 없는 이름을 주면 오류가 나니, 모르면 `CAM-01` 로 먼저 해 보세요.

```powershell
interior3d preview "$HOME\Documents\3d-test\c02\c02_two_rooms.scene.json" --camera CAM-01
start "$HOME\Documents\3d-test\c02\renders\rev-0000\preview_CAM-01.png"
```

`--camera CAM-01 --camera CAM-02` 처럼 여러 개를 한 번에 줄 수도 있습니다. 카메라가 없는 도면이면 이 단계는 건너뛰고 5-3의 위에서 본 그림만 봅니다.

### 5-5. 마감재 등록해서 깔아 보기 (선택, 무료)

도면에 적힌 마감재 코드로 샘플 사진을 등록하면, 다시 조립할 때 그 무늬가 실제 크기로 깔립니다. 아래는 가로 600, 세로 600mm 타일 예시입니다. `--code` 에는 5-3에서 `[SCENE-011]` 경고에 나온 코드를 적습니다.

```powershell
interior3d asset finish "$HOME\Pictures\타일.jpg" --category tile --name "포세린 타일" --tile 600x600 --gloss matte --code TL-PORC-01
interior3d library approve TL-PORC-01
interior3d library list
```

그다음 5-3의 assemble 명령을 다시 실행합니다. 등록한 파일은 `3dinterior\data\library\` 에 쌓입니다.

### 5-6. 사진으로 3D 가구 만들기 (선택, 가구 1개에 약 $0.55)

준비물은 글로벌 사이트(https://developers.tripo3d.ai)에서 만든 Tripo 계정의 API 키와 충전한 잔액, 제품 사진입니다. 중국 사이트(.com)에서 만든 키는 쓸 수 없습니다.

사진이 2장 이상이면 파일 이름에 방향을 넣습니다: `정면.jpg`, `왼쪽.jpg`, `뒷면.jpg`, `오른쪽.jpg`, `45도.jpg`. 정면 사진은 꼭 있어야 합니다. 옆·뒷면 사진이 없으면 45도 사진 1장으로 만들고, 45도도 없으면 정면 사진으로 만듭니다.

1. 필요한 프로그램을 더 설치합니다 (한 번만).

   ```powershell
   pip install -e ".[dev,gen]"
   ```

2. 키를 넣습니다. 아래 명령을 치고 **키를 붙여 넣은 뒤 Enter**를 누릅니다. 화면에 키 대신 `*`가 나오는 것이 정상입니다. 키는 이 PC의 `.env` 파일에만 저장되고, 바로 이어서 잔액이 나오면 연결된 것입니다. 여기까지는 무료입니다.

   ```powershell
   interior3d asset tripo-key
   ```

3. 엑셀 양식을 만들어 제품 정보를 적습니다. 사진은 `사진\소파` 처럼 제품마다 폴더 하나에 넣고, 엑셀의 "사진폴더" 칸에 그 폴더 이름(소파)을 적습니다.

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\Documents\3d-test\사진\소파" | Out-Null
   interior3d asset excel-template "$HOME\Documents\3d-test\등록.xlsx"
   ```

4. 접수하고 예상 비용과 보낼 사진을 봅니다 (무료). 화면에 나온 폴더를 열어 **제품 전체가 보이는지** 확인합니다.

   ```powershell
   interior3d asset intake-excel "$HOME\Documents\3d-test\등록.xlsx" --photos "$HOME\Documents\3d-test\사진" --commit
   interior3d asset gen --all-pending --dry-run
   ```

5. 실제로 만듭니다. **이 명령부터 사진이 Tripo로 전송되고 비용이 듭니다.**

   ```powershell
   interior3d asset gen --all-pending
   ```

6. 정면 방향을 확인합니다 (무료). 5번이 끝나면 나오는 "정면 방향 확인" 파일(`front.html`)을 열면 제품 사진과 3D의 네 방향이 함께 보입니다. 제품의 앞면이 보이는 그림이 "지금 정면"이면 그대로 두고, 다른 그림이면 그 아래에 적힌 명령을 실행합니다.

   ```powershell
   interior3d asset front SOFA-A01
   ```

키를 채팅, 메일, 화면 캡처에 넣지 마세요. 새어 나갔다면 Tripo 화면에서 그 키를 지우고 새로 만들면 됩니다.

### 다른 시험 도면

새 도면마다 **폴더를 새로** 만들고 5-1~5-4에서 폴더 이름과 파일 이름만 바꿉니다.

| 파일 | 내용 |
|---|---|
| c01_box_room | 방 하나 |
| c03_l_shape | ㄱ자 방 |
| c06_doors | 여러 종류의 문 |
| c07_furniture | 가구 |
| c13_builtins | 붙박이장 |
| c14_floor_pattern | 바닥 타일 무늬 |
| c16_ceiling_lights | 천장 조명 |

각 도면의 정답은 `testdata\synthetic\expected\` 에 있습니다.

## 6. 실제 회사 도면으로 돌려 보기

순서는 5와 똑같습니다. 다른 점은 **DWG 파일을 DXF로 미리 바꾸지 않고 parse 명령 뒤에 DWG 파일 경로를 그대로 적는다**는 것뿐입니다. parse가 ODA File Converter를 뒤에서 불러 DXF로 바꾼 뒤 읽습니다. 원본 DWG는 바뀌지 않습니다.

### 6-1. 작업 폴더 만들고 도면 복사

원본 도면 폴더를 그대로 써도 되지만, 결과 파일이 원본 옆에 섞이지 않게 작업 폴더에 복사하는 것을 권합니다. 예: 현대슈퍼빌 도면이 `D:\도면\현대슈퍼빌0625.dwg` 에 있다면

```powershell
New-Item -ItemType Directory -Force "$HOME\Documents\3d-test\hyundai" | Out-Null
Copy-Item "D:\도면\현대슈퍼빌0625.dwg" "$HOME\Documents\3d-test\hyundai\"
```

`D:\도면\현대슈퍼빌0625.dwg` 부분은 "경로로 복사"로 얻은 실제 경로로 바꿉니다. 파일 탐색기에서 끌어다 놓아 복사해도 됩니다.

### 6-2. 해석 (parse)

```powershell
interior3d parse "$HOME\Documents\3d-test\hyundai\현대슈퍼빌0625.dwg"
start "$HOME\Documents\3d-test\hyundai\현대슈퍼빌0625.report.html"
```

- 큰 도면은 **1~2분** 걸립니다. 그동안 화면에 아무것도 안 나와도 정상입니다.
- 결과: 같은 폴더에 `현대슈퍼빌0625.scene.json`, `현대슈퍼빌0625.report.html`

보고서에서 볼 것:

1. **평면 후보 표.** 한 DWG 안에 실측 평면, 철거 평면, 최종 평면 등 여러 평면이 있으면 시스템이 최종 평면 하나를 골라 ✔ 표시합니다. 평면 그림이 최종 평면이 아니면, 표에서 맞는 후보 번호를 찾아 다시 해석합니다.

   ```powershell
   interior3d parse "$HOME\Documents\3d-test\hyundai\현대슈퍼빌0625.dwg" --plan-candidate 2
   ```

2. **평면 그림**에서 벽·문·창이 도면과 맞는지, 실 이름이 제대로 붙었는지.
3. **경고 목록**. 못 읽은 것과 그 위치가 나옵니다. 이상한 점은 보고서 화면을 캡처해 알려 주시면 해석기를 고칩니다 (도면을 고치실 필요는 없습니다).

### 6-3. 3D 장면과 그림 (assemble, preview)

```powershell
interior3d assemble "$HOME\Documents\3d-test\hyundai\현대슈퍼빌0625.scene.json" --preview
start "$HOME\Documents\3d-test\hyundai\renders\rev-0000\preview_overview.png"
```

도면에 시점 기호가 있으면 (`.scene.json` 의 `"cameras"` 확인):

```powershell
interior3d preview "$HOME\Documents\3d-test\hyundai\현대슈퍼빌0625.scene.json" --camera CAM-01
```

### 6-4. 투시도 만들기 (render, 무료)

이 PC의 NVIDIA RTX 그래픽 카드로 최종 품질 이미지를 만듭니다. 처음에는 시점 하나로 해 보세요.

시점이 자동으로 잡히는 방식이 4주차에 바뀌었습니다. 예전에 만든 `.scene.json` 이 있으면 6-2의 parse를 한 번 다시 실행한 뒤 진행합니다.

```powershell
interior3d assemble "$HOME\Documents\3d-test\hyundai\현대슈퍼빌0625.scene.json" --bundle
interior3d render "$HOME\Documents\3d-test\hyundai\bundle\rev-0000" --cameras CAM-01
start "$HOME\Documents\3d-test\hyundai\renders\rev-0000\CAM-01.png"
```

- 처음 한 번은 Blender가 그래픽 카드용 준비를 하느라 몇 분 더 걸릴 수 있습니다.
- 끝나면 걸린 시간과 GPU 메모리 최댓값이 화면에 나오고, `renders\rev-0000\render_result.json` 에도 남습니다. **이 두 값을 알려 주시면** 이 PC로 계속 렌더할지, 클라우드가 필요한지 정할 수 있습니다.
- 여러 장은 `--cameras CAM-01,CAM-07,CAM-08` 처럼 적습니다. `--cameras` 를 빼면 모든 방을 렌더합니다.
- 멈추려면 Ctrl+C를 누릅니다. 이미 끝난 그림은 남습니다.
- 그래픽 카드를 찾지 못했다고 나오면 NVIDIA 드라이버를 최신으로 업데이트해 주세요.
- `[RENDER-013]` 이 나오면 그래픽 드라이버 문제로 빠른 방식(OptiX) 대신 CUDA 방식으로 렌더한 것입니다. 그림은 그대로 쓰셔도 됩니다. 드라이버를 최신 Studio 버전으로 바꾼 뒤에도 계속 나오면, 명령 끝에 `--device CUDA` 를 붙여 실패하는 단계를 건너뛸 수 있습니다.

### 6-5. 만든 가구를 도면 자리에 놓고 렌더하기 (무료)

5-6에서 만든 소파를 거실 소파 자리에 놓는 예시입니다. `3dinterior` 폴더에서 `(.venv)` 가 켜진 상태로 실행합니다. 결과는 `data\projects\hyundai\` 에 쌓입니다.

1. 가구를 승인합니다. 승인한 가구만 놓을 수 있습니다. 이미 승인했다면 상태를 바꿀 수 없다고 나오는데, 그대로 넘어가면 됩니다.

   ```powershell
   interior3d library approve SOFA-A01
   ```

2. 도면으로 프로젝트를 만들고 읽습니다 (몇 분). 처음 한 번만 합니다.

   ```powershell
   interior3d project create "현대슈퍼빌" --id hyundai --drawing "$HOME\Documents\3d-test\hyundai\현대슈퍼빌0625.dwg"
   interior3d project run hyundai --until parse
   ```

3. 거실 가구 번호를 봅니다. 도면에 이름이 없는 가구는 크기로 찾습니다. 이 도면의 소파는 `3200×1200` 이고 번호는 `F-009` 입니다.

   ```powershell
   interior3d project furniture hyundai --room 거실
   ```

4. 그 번호에 소파를 지정합니다. `버전 1을 만들었습니다` 가 나오면 됩니다.

   ```powershell
   interior3d project change hyundai F-009 asset_code SOFA-A01
   ```

5. 3D 장면을 만들고 렌더합니다. `--cameras` 에 가구 번호를 쓰면 그 가구를 가까이 앞에서 본 그림이 나옵니다.

   ```powershell
   interior3d project run hyundai --from assemble --until assemble
   interior3d render data\projects\hyundai\bundle\rev-0001 --cameras CAM-01,F-009
   start data\projects\hyundai\renders\rev-0001
   ```

- 가구를 다시 지정할 때마다 버전 번호가 1씩 늘어납니다. 5번의 `rev-0001` 을 4번에서 나온 번호로 바꿔 주세요 (버전 2 → `rev-0002`).
- 제품이 도면 자리보다 50mm까지 큰 것은 놓을 수 있습니다. 더 크면 들어가지 않는다고 나옵니다.
- 새 코드를 받은 뒤 도면을 다시 읽으려면 `interior3d project run hyundai --from parse --until parse` 를 실행합니다. 지정한 가구는 이어 받지만 **가구 번호와 버전 번호가 바뀔 수 있으니** 3번 목록과 `interior3d project status hyundai` 로 확인해 주세요.

### 6-6. 잘 안 될 때

- `DWG 변환기를 찾을 수 없습니다`: ODA File Converter가 설치되지 않았거나 기본 위치가 아닙니다 (1-4, 3-3).
- 한글 파일 이름에서 변환이 실패하면 작업 폴더의 복사본 이름을 영문으로 바꿔 다시 해 보세요 (예: `hyundai.dwg`).
- 변환을 직접 하고 싶다면: 시작 메뉴에서 **ODA File Converter** 를 열고, 입력 폴더 = DWG가 있는 폴더, 출력 폴더 = 작업 폴더, Output version = **ACAD2018**, Output file type = **DXF** 로 두고 Start를 누릅니다. 그다음 만들어진 `.dxf` 파일 경로로 6-2부터 하면 됩니다.

## 7. (참고) 프로젝트 관리자 명령

여러 단계를 이어서 관리하는 ⑧ 프로젝트 관리자도 일부 확인할 수 있습니다. 지정하지 않은 가구가 있으면 **"가구·마감 지정, 에셋 준비" 단계에서 멈추는 것이 정상**입니다.

```powershell
interior3d project create "시험 2실" --id test-two --drawing testdata\synthetic\dxf\c02_two_rooms.dxf
interior3d project run test-two
interior3d project confirm test-two review_warnings
interior3d project status test-two
```

결과는 `data\projects\test-two\` 에 쌓입니다 (`scene\rev-0000.json`, `input\...report.html`).

## 8. 결과 파일 위치 정리

| 무엇 | 어디 |
|---|---|
| 장면 명세 JSON | 도면 옆 `<도면이름>.scene.json` |
| 해석 보고서 | 도면 옆 `<도면이름>.report.html` |
| Blender 파일 | 장면 명세 옆 `blend\rev-0000.blend` |
| 미리보기 그림 | 장면 명세 옆 `renders\rev-0000\preview_overview.png`, `preview_CAM-01.png` |
| 프로젝트 관리자 결과 | `data\projects\<프로젝트 id>\` |

## 9. 자주 나는 문제

| 화면 메시지 | 해결 |
|---|---|
| `python` 을 찾을 수 없음 / Microsoft Store가 열림 | Python 설치 때 "Add python.exe to PATH" 를 빠뜨렸습니다. Python을 다시 설치하면서 체크하세요. |
| `Activate.ps1 ... 이 시스템에서 스크립트를 실행할 수 없으므로` | 3-1 명령을 실행하세요. |
| `interior3d` 를 찾을 수 없음 | 가상 환경이 꺼져 있습니다. `.\.venv\Scripts\Activate.ps1` |
| `Blender를 찾지 못했습니다` | Blender 5.2 LTS가 설치됐는지 확인하세요. 기본 위치가 아니면 3-3의 `blender_bin` 을 적어 주세요. |
| `DWG 변환기를 찾을 수 없습니다` | ODA File Converter가 설치됐는지 확인하세요. 기본 위치가 아니면 3-3의 `oda_converter` 를 적거나, 6번 끝의 수동 변환 방법을 쓰세요. |
| `설정 파일 ... 의 N번째 줄에 문법 오류가 있습니다` | 메시지의 "고칠 방법"대로 그 줄을 고치세요. 기본 위치에 설치했다면 설정 파일이 필요 없으니 지워도 됩니다: `Remove-Item config\settings.toml` |
| `Blender 실행이 실패했습니다` | 아래 붙은 기록을 그대로 복사해 개발 담당(Claude)에게 전달해 주세요. |
