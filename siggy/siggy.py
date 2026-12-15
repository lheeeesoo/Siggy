"""터미널에서 KIS 인증 후 로컬 Siggy를 실행합니다."""
import importlib.util
import os
import subprocess
import sys
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path

from collector import CollectError, _kis, _token

KEY_NAMES = ("KIS_APP_KEY", "KIS_APP_SECRET")


def main():
    if any(importlib.util.find_spec(name) is None for name in ("streamlit", "plotly", "yfinance", "requests")):
        print("실행에 필요한 패키지가 없습니다. requirements.txt를 설치해 주세요.", file=sys.stderr)
        return 1

    for attempt in range(3):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                for name in KEY_NAMES:
                    if not os.environ.get(name, "").strip():
                        value = getpass(f"{name} 입력: ").strip()
                        if value:
                            os.environ[name] = value
            if any(not os.environ.get(name, "").strip() for name in KEY_NAMES):
                raise CollectError("KIS 앱 키와 시크릿이 모두 필요합니다.")
            token = _token(_kis(), credentials=tuple(os.environ[name] for name in KEY_NAMES))
        except (GetPassWarning, EOFError, KeyboardInterrupt):
            print("키를 숨길 수 있는 터미널에서 다시 실행해 주세요.", file=sys.stderr)
            return 1
        except KeyError:
            print("KIS_ENV에는 demo 또는 real을 지정해 주세요.", file=sys.stderr)
            return 1
        except CollectError as exc:
            print(str(exc), file=sys.stderr)
            for name in KEY_NAMES:
                os.environ.pop(name, None)
            if attempt < 2:
                print("키와 KIS_ENV를 확인해 주세요. 발급 제한에 걸렸다면 1분 후 다시 입력해 주세요.")
        else:
            env = {**os.environ, "SIGGY_KIS_TOKEN": token}
            app = Path(__file__).with_name("app.py")
            command = [
                sys.executable, "-X", "utf8", "-m", "streamlit", "run", str(app),
                "--server.address=127.0.0.1", "--server.port=8501",
                "--server.headless=false", "--browser.serverAddress=localhost",
                "--browser.gatherUsageStats=false",
            ]
            try:
                return subprocess.call(command, env=env)
            except KeyboardInterrupt:
                return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
