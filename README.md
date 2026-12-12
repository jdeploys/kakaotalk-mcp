# KakaoTalk MCP — 기본 직접 승인과 한시적 답장

[kronenz/kakaotalk-mcp](https://github.com/kronenz/kakaotalk-mcp)의
`7b41dd9da473e7a9e2f4b07ec27bdf3289fcc5fb`에서 분기했습니다.
원저작자의 MIT 라이선스를 유지합니다.

**기본은 읽기 전용이며, 일반 전송은 매번 사용자의 로컬 승인이 필요합니다.**
설정이 없으면 어떤 방도 읽지 않습니다. **허용한 열린 방은 MCP 한 번 호출로
자동으로 읽습니다.** 사용자가 메시지를 선택하거나 복사할 필요가 없습니다.
방 열기는 별도 호출이며 읽음 처리될 수 있습니다. 전역 키보드·마우스 입력은 보내지 않습니다.

## 변경한 보안 경계

- 방 이름은 로컬 설정의 정확한 허용 목록과 일치해야 합니다. 와일드카드는 허용하지 않습니다.
- 창 클래스뿐 아니라 실행 파일의 절대 경로와 소유 프로세스를 확인합니다.
- 같은 이름의 열린 방이 여러 개면 거부합니다.
- 매 호출마다 검증한 메시지 목록에 복사를 요청하고 새 클립보드 시퀀스를 확인합니다. 이전 클립보드를 대화로 반환하지 않습니다.
- 소유 창은 요청한 방 또는 같은 카카오톡 프로세스의 검증된 메인 창이어야 합니다. 크기를 확인한 뒤 텍스트만 읽습니다.
- 읽기는 카카오톡의 복사 기능을 사용하므로 클립보드가 해당 대화로 바뀝니다. 다른 앱의 기존 클립보드 내용은 읽지 않습니다.
- 일반 전송은 정확한 방과 메시지 전체를 보여 주는 Windows 승인 창에서 직접 확인해야 합니다.
- 일괄 전송·멘션·이미지 송수신·전역 이미지 캐시 접근·자동 모니터링은 제공하지 않습니다.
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
  "kakaotalk_exe": "C:\\Program Files (x86)\\Kakao\\KakaoTalk\\KakaoTalk.exe",
  "send_enabled": false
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
    "kakaotalk-secure": {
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
2. `kakao_search_rooms`로 허용된 이름을 찾습니다. 카카오톡 채팅 탭에 행 전체가 보이면
   `kakao_get_unread_count`로 먼저 확인한 뒤 `kakao_open_room`으로 엽니다.
   Windows 한국어·영어 OCR과 기본 밝은 테마가 필요합니다. 목록 밖의 방을 자동 스크롤하지 않습니다.
   배지 추정값이 0이면 읽기를 생략하고 null이면 미확인 범위를 단정하지 마세요.
3. 해당 방에 `kakao_read_messages` 또는 `kakao_extract_links`를 호출합니다.
4. 다시 읽을 때도 도구를 호출하면 됩니다. 선택·복사·포커스 전환은 필요하지 않습니다.

현재 앱에 로드된 대화만 읽습니다. 과거 대화를 자동으로 스크롤해서 불러오지는 않습니다.
복사된 대화는 클립보드에 남으며 메시지 목록이 선택된 상태로 표시될 수 있습니다.
다른 앱의 클립보드나 알 수 없는 소유 창의 데이터는 반환하지 않습니다.
읽는 동안 카카오톡에서 별도로 복사하거나 수정 키를 누르는 동작은 피하세요.
2026-12-11 Windows PC의 실제 열린 방에서 최근 메시지 5개를 연속 두 번,
각 약 47ms에 읽는 것을 확인했습니다. 다른 버전의 호환성과 실제 전송은 별도 검증이 필요합니다.

## 한시적 답장

별도 로컬 설정에서 허용 방이 하나이고 전송이 켜져 있을 때만
`"reply_to": {"room": "방 이름", "sender": "표시 이름", "until": 0}`을 지정할 수 있습니다.
until은 만료 시각(Unix 초)이며 0이면 만료 상태입니다. `kakao_reply_once`는 최근 조회의
context_id와 마지막 발신자가 일치할 때 승인창 없이 단체방에 한 번 답합니다.
자동 감시하지 않습니다. 표시 이름은 계정 인증 수단이 아닙니다.

## 일반 텍스트 전송: 매번 직접 승인

로컬 설정의 `send_enabled`를 `true`로 바꾼 경우에만 전송 요청을 받습니다.
허용 목록에 등록한 방을 열어 두고, 입력창에 작성 중인 초안이 없어야 합니다.
카카오톡은 Enter로 전송하는 설정을 전제로 하며, 이 프로그램이 카카오톡 설정을 변경하지는 않습니다.
Python에 Tkinter가 없거나 Windows 승인 창을 표시할 수 없으면 전송을 거부합니다.

1. `kakao_send_message`에 정확한 방 이름과 메시지를 전달합니다.
2. 별도 승인 창에서 방과 원문 전체를 확인합니다. 메시지는 일반 텍스트로 표시되며 스크롤할 수 있습니다.
3. 확인 체크박스를 선택하고 **이번 1건 전송 승인** 버튼을 직접 누릅니다.
4. 승인 후에도 허용 목록·실행 파일·프로세스·입력창·초안 내용을 다시 확인합니다.

Enter/Escape, 취소, 창 닫기, 120초 시간 초과와 MCP 요청 취소는 승인을 주지 않습니다.
승인은 저장하지 않으며, 다음 전송에는 새 승인 창이 필요합니다.
동시 승인 요청은 거절하고 한 서버 프로세스에서 승인 창을 10초에 한 번만 표시합니다.
에이전트가 승인 창을 클릭하거나 셸/컴퓨터 제어 도구로 우회해서는 안 됩니다.

최대 2,000자의 텍스트만 지원하며, 보이지 않는 제어·서식 문자와 방향 제어 문자는 거부합니다.
검증한 입력창에만 Windows 메시지를 보냅니다. 포커스 이동, 클립보드 붙여넣기, 전역 Enter 입력은 사용하지 않습니다.
승인부터 처리 종료까지 카톡 입력창을 동시에 편집하지 마세요.

`submission_attempted`는 전송 명령을 보냈다는 뜻이며 수신 완료를 보장하지 않습니다.
`delivery_unknown`이면 전송 여부를 알 수 없으므로 직접 카톡을 확인해야 합니다.
`draft_only`이면 입력창에 텍스트가 남을 수 있습니다. 자동으로 지우거나 다시 보내지 않습니다.
실제 수신 확인은 구현하지 않았으며 자동 재시도도 하지 않습니다.

| 도구 | 기능 |
|---|---|
| `kakao_health_check` | 읽기 전용/직접 승인 모드, 전송 활성화 여부, 허용 방 수, 검증된 열린 창 상태 |
| `kakao_open_room(room_name)` | 목록에 보이는 허용 방 열기. 이미 열려 있으면 그대로 반환 |
| `kakao_get_unread_count(room_name)` | 방을 열기 전 목록의 빨간 배지 추정값. 판독 실패 시 null |
| `kakao_search_rooms(query)` | 닫힌 방을 포함해 허용 목록에서 부분 이름 검색, 열린 창 수 표시. 실제 방 존재 여부는 별도 확인 필요 |
| `kakao_list_open_rooms` | 허용된 이름의 열린 방만 표시 |
| `kakao_read_messages` | 허용된 열린 방을 자동으로 읽어 최근 1~100개 메시지 반환 |
| `kakao_extract_links` | 같은 읽기 제한을 적용해 URL 추출, 네트워크 요청 없음 |
| `kakao_reply_once` | 단일 방·마지막 발신자·조회 내용·만료 시각을 확인하고 한 번 답장 |
| `kakao_send_message` | 로컬에서 이번 방·원문을 직접 승인한 뒤 텍스트 1건 전송 시도 |

## 검증과 개발

```powershell
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m bandit -r src -q
.venv\Scripts\python.exe -m pip_audit -r requirements.txt -r requirements-build.txt --disable-pip --no-deps
```

회귀 테스트는 허용 목록 우회, 잘못된 제한값, 다른 앱/방의 클립보드, 복사 실패와 키 상태 복구,
실행 파일 불일치, 중복 이름, 크기 제한, 승인·취소·만료·설정 철회 및 실제 MCP stdio 연결을 검사합니다.
실제 대화 내용이나 메시지 전송을 사용하지 않습니다.
