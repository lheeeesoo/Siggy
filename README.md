# Siggy

Siggy는 KODEX 200 매매 신호와 목표 비중을 확인하는 로컬 앱입니다. 위험관리 6조의 팀 전략 drp+VIX와 공개 전략 14개를 담았습니다. 실제 주문은 사용하는 증권사에서 직접 냅니다.

![Siggy의 전략 목록과 매매 신호 차트](docs/images/signals.png)

## Windows에서 실행하기

1. GitHub에서 이 저장소를 내려받아 압축을 풀고, 폴더를 PowerShell로 엽니다.
2. Python 3.12 이상을 준비하고 아래 명령을 실행합니다.

```powershell
python -m venv .venv
& ".\.venv\Scripts\python.exe" -m pip install -r ".\siggy\requirements.txt"
& ".\.venv\Scripts\python.exe" -X utf8 ".\siggy\siggy.py"
```

3. PowerShell에 한국투자증권 Open API 앱 키와 시크릿을 입력합니다. 입력값은 터미널에 표시되지 않습니다. 기본값은 모의용 API 키입니다. 실전용 키를 사용하는 경우 실행 전에 PowerShell에서 `$env:KIS_ENV = "real"`을 설정합니다. 두 환경 모두 이 앱에서는 시세 조회에 사용합니다.
4. 인증 후 [Siggy](http://localhost:8501)가 열립니다. 처음에는 KODEX 200 일봉과 VIX·VIX3M을 내려받으므로 몇 분 걸릴 수 있습니다. 실행을 종료하려면 PowerShell에서 Ctrl+C를 누릅니다.

## 기능

- **신호** · KODEX 200 캔들 차트, 비중 변화, 전략 신뢰도, 저장 시세 날짜를 확인합니다. 장중 잠정 신호와 확정 종가는 화면에서 구분합니다.
- **전략 만들기** · 팀의 제작 프롬프트와 양식을 이용해 Python 전략을 작성하고 등록 검사를 거칩니다.
- **백테스트** · 전략과 기간을 선택하고, 공개·사용자 전략에 하네스 1·2를 적용해 KODEX 200 계속 보유와 비교할 수 있습니다.

![Siggy의 전략 제작과 등록 검사 화면](docs/images/strategy-builder.png)

## 배포본의 데이터와 등급

시세 및 사용자 전략 등록부는 실행하는 PC의 `siggy/data/`에 저장됩니다. 기본 전략의 등급은 팀이 계산한 평가 결과입니다. 사용자 전략은 별도의 팀 평가 자료가 없으면 **미평가**로 표시됩니다. 팀원 하네스 v6는 보관 자료에 의존하며 이 배포본의 선택 옵션에서 제외했습니다.

앱 키나 시크릿은 README나 GitHub에 올리지 말고 실행할 때 터미널에서 직접 넣으세요.
