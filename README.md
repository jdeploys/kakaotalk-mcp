# KakaoTalk MCP — 읽기 전용 보안 포크

[kronenz/kakaotalk-mcp](https://github.com/kronenz/kakaotalk-mcp)의
`7b41dd9da473e7a9e2f4b07ec27bdf3289fcc5fb`에서 분기했습니다.
원저작자의 MIT 라이선스를 유지합니다.

**자동 전송이 없는 보수적인 읽기 전용 버전입니다.**
설정이 없으면 어떤 방도 읽지 않습니다. 사용자가 허용한 방에서 **직접 선택하고
Ctrl+C로 복사한 메시지**만 MCP에 반환합니다.
자동으로 방을 열거나 키보드·마우스를 조작하지 않습니다.

## 변경한 보안 경계

- 방 이름은 로컬 설정의 정확한 허용 목록과 일치해야 합니다. 와일드카드는 허용하지 않습니다.
- 창 클래스뿐 아니라 실행 파일의 절대 경로와 소유 프로세스를 확인합니다.
- 같은 이름의 열린 방이 여러 개면 거부합니다.
- 클립보드 소유 창이 요청한 방인지 확인합니다. 서버 시작 전 복사한 내용과 이미 읽은 선택은 거부합니다.
- 클립보드를 덮어쓰거나 비우지 않습니다. 크기를 확인한 뒤 텍스트만 읽습니다.
- 메시지 전송·일괄 전송·멘션·이미지 송수신·전역 이미지 캐시 접근·자동 모니터링은 코드에서 제거했습니다.
- stdio만 사용합니다. HTTP 포트를 열지 않습니다.
- 채팅 내용과 URL을 신뢰할 수 없는 데이터로 표시합니다. URL을 자동으로 방문하지 않습니다.
- 런타임·빌드·개발 의존성을 버전과 SHA-256 해시로 고정했습니다.

이 경계는 OS 샌드박스가 아닙니다. 지원 범위와 남은 위험은 [SECURITY.md](SECURITY.md)를 확인하세요.

## 설치

Windows, Python 3.12 이상, 로그인된 카카오톡 PC 앱이 필요합니다.
잠금 파일과 테스트는 Windows / Python 3.12에서 확인했습니다.
관리자 권한은 필요하지 않습니다.

```powershell
git clone https://github.com/jdeploys/kakaotalk-mcp.git
cd kakaotalk-mcp
.\scripts\install.ps1
```

설치 스크립트는 프로젝트의 `.venv`에 해시가 고정된 의존성과 로컬 패키지를 설치합니다.
실행 정책 때문에 스크립트가 차단되면 정책을 변경하지 말고, 스크립트의 명령을 검토한 뒤
PowerShell에서 개별 실행할 수 있습니다.

**`uvx kakaotalk-mcp`나 `pip install kakaotalk-mcp`는 이 보안 포크가 아닌 원본 패키지를 받습니다.**

## 로컬 설정

`config.example.json`을 `config.json`으로 복사합니다.
기본 예제는 방 접근을 전부 차단합니다. 사용할 방과 실제 설치 경로를 직접 입력하세요.

```json
{
  "allowed_rooms": ["읽기를 허용할 정확한 방 이름"],
  "kakaotalk_exe": "C:\\Program Files (x86)\\Kakao\\KakaoTalk\\KakaoTalk.exe"
}
```

위 실행 파일 경로는 예시입니다. 실제 설치된 파일 경로를 사용해야 합니다.
설정은 MCP 도구로 변경할 수 없으며 매 호출마다 다시 읽습니다.
실제 방 이름이 들어간 설정은 저장소나 동기화 폴더에 올리지 마세요.

MCP 클라이언트에 아래처럼 **설치한 포크의 Python 절대 경로**를 등록합니다.
`-I`는 현재 폴더와 PYTHONPATH에서 임의 모듈을 읽는 것을 막습니다.

```json
{
  "mcpServers": {
    "kakaotalk-readonly": {
      "command": "C:\\path\\to\\kakaotalk-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-I", "-m", "kakao_mcp"],
      "env": {
        "KAKAO_MCP_CONFIG": "C:\\path\\to\\kakaotalk-mcp\\config.json"
      }
    }
  }
}
```

## 사용 순서

1. MCP 서버를 시작합니다.
2. 허용한 카카오톡 방을 별도 창으로 엽니다.
3. 공유할 메시지를 직접 선택하고 Ctrl+C로 복사합니다.
4. 해당 방에 `kakao_read_messages` 또는 `kakao_extract_links`를 호출합니다.
5. 같은 선택을 다시 읽거나 링크를 별도로 추출하려면 다시 복사합니다.

복사한 내용은 원래의 클립보드에 그대로 남습니다.
일부 카카오톡 버전이 별도의 숨겨진 창을 클립보드 소유자로 사용하면 읽기를 거부합니다.
그 경우 확인을 우회하거나 다른 앱의 클립보드를 대신 반환하지 않습니다.
현재 PC의 카카오톡과 실제 메시지 읽기 호환성은 별도 검증이 필요합니다.

| 도구 | 기능 |
|---|---|
| `kakao_health_check` | 읽기 전용 모드, 허용 방 수, 검증된 열린 카카오톡 창 상태 |
| `kakao_list_open_rooms` | 허용된 이름의 열린 방만 표시 |
| `kakao_read_messages` | 새로 복사한 선택에서 최근 1~100개 메시지 반환 |
| `kakao_extract_links` | 같은 읽기 제한을 적용해 URL 추출, 네트워크 요청 없음 |

## 검증과 개발

```powershell
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m bandit -r src -q
.venv\Scripts\python.exe -m pip_audit -r requirements.txt -r requirements-build.txt --disable-pip --no-deps
```

회귀 테스트는 허용 목록 우회, 잘못된 제한값, 다른 앱/방의 클립보드, 재읽기,
실행 파일 불일치, 중복 이름, 크기 제한과 실제 MCP stdio 연결을 검사합니다.
실제 대화 내용이나 메시지 전송을 사용하지 않습니다.
