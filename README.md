# Diane

Sara 위에서 도는 감시 비서다. noa가 대문 하나, 일 하나(차량, 번호판, 사람, 동물)에 맞춘 것이라면, Diane은 모든 카메라를
보면서 무엇이 의미 있는지 스스로 판단한다. Sara는 눈과 기억이고 판단은 하지 않는다. Diane은 판단과 방침을 맡고,
Sara는 다른 에이전트와 똑같이 명령줄(`sara api`가 설명서)로만 쓴다.

## 단계

```
Sara의 동작/소리 이벤트 (--events, 공짜, 매초)
  → 공짜 거르기: 카메라별 정책의 무시 영역, 감시 영역, 최소 길이, 10분당 상한
  → 로컬 사물 인식과 추적 (공짜, raptor GPU 1, tools/vision_server.py, venv-detect의 최신 Ultralytics):
       noa의 YOLOv9c를 그 순간의 원본 사진에 (COCO 80종 + 트랙터, 여우, 오소리, 노루, 멧돼지, 당나귀, 토끼, 너구리, 동물),
       이벤트 앞뒤 2초를 더한 영상(10 fps)을 YOLO26x(COCO)와 YOLOE-26x(카메라별 어휘)로 추적: 무엇이, 몇, 움직였나
  → 첫눈: Haiku 5.5. 이벤트 전후 시트, 움직인 영역 확대, 탐지기 결과, 정책 → 진짜/가짜, 무엇, 몇, 경중 0-3, 근거
  → 둘째 눈: Opus 5.5. 경중 2 이상이거나 첫눈이 올리면 앞뒤를 더 길게 보고 확인, 즉시 알릴지 아침 보고로 둘지
  → 감독: Opus 5.5가 몇 시간마다 카메라별 판정 통계와 표본을 보고 정책을 고침
          (Diane 쪽 거르기, YOLOE 어휘, 사물 인식 관문, 첫눈에게 주는 지시와 경중 기준, 허락되면 Sara의 --motion-ignore / --motion-area)
```

경중: 0 가짜(빛, 그림자, 비, 벌레, 화면 등), 1 일상(고양이, 낮의 직원과 손님, 새), 2 아침 보고(야생동물, 오리 떼,
드문 시간의 사람이나 차), 3 즉시(밤의 침입자, 오리 울타리의 포식자, 연기나 불, 카메라 훼손).
현장의 상시 지시는 `diane/policy.py`의 `SITE_ORDERS`에 있다(주인의 말, 2026-12-16 밤). 주인이 고친다.
카메라별 주인 메모(`diane.py note`, `data/owner.json`)는 두 모델과 감독이 다 읽고, 감독은 바꾸지 못한다(렌즈의 거미, 오늘 밤 행사 같은 사실).

## 파일

| 파일 | 하는 일 |
|---|---|
| `diane.py` | 명령: `run`, `status`, `last`, `review`, `morning`, `label`, `policy`, `note` (주인 메모: `note 카메라 "사실"`, `--clear N`) |
| `diane/watch.py` | 상주 루프: 이벤트 받기, 묶기(같은 카메라에서 3초 안의 것), 탐지기, 첫눈, 둘째 눈, 감독 |
| `diane/triage.py` | 첫눈(Haiku)의 입력과 답의 형식 |
| `diane/supervisor.py` | 둘째 눈과 감독(Opus)의 입력과 답의 형식. 거절 시 서버 쪽 대체 모델(`fallbacks: "default"`) |
| `diane/policy.py` | 카메라별 정책, 공짜 거르기, 상시 지시와 기본 경중 기준 |
| `diane/saracfg.py` | cameras.ini의 그 카메라 `opts`에서 동작 영역 옵션만 바꾼다. 나머지는 한 글자도 안 바꾼다. 백업은 `data/backups/` (600) |
| `diane/detector.py`, `tools/vision_server.py` | 사물 인식과 추적 서버(모델 셋을 한 프로세스에), 그 결과의 요약과 관문 |
| `diane/ledger.py` | 장부(SQLite): 이벤트, 판정, 사건, 검토, 바뀐 설정, 주인의 표시, 비용 |
| `diane/report.py` | 하루 보고서 `data/reports/날짜.md`, 아침 요약, 즉시 알림 `data/alerts.jsonl` |

`data/`(장부, 정책, 사진, 보고서, 백업)는 git에 들어가지 않는다.

## 안전장치

- `cavanon`은 바꾸지도 재시작하지도 않는다(YouTube로 송출).
- Sara 설정 변경: 카메라마다 6시간에 한 번까지, 무시 영역 합이 화면의 60 %를 넘지 않게, 감시 영역은 10 % 이상,
  변경 전 백업, 바꾼 뒤 그 카메라만 id로 재시작. `settings.json`의 `"sara_changes": "propose"`면 제안만 한다.
- 하루 예산(`budget_usd_per_day`, 기본 $5)을 넘으면 모델은 부르지 않고 세기만 한다.
- 모든 판단과 변경이 장부에 남는다. 주인이 `diane label`로 맞다/틀리다를 적으면 그것이 시험 세트가 된다.

## 실행

```
python3 -m venv venv && venv/bin/pip install -r requirements.txt
python3 -m venv venv-detect && venv-detect/bin/pip install -r requirements-detect.txt   # 약 6 GB, 가중치는 첫 사용 때 models/로
ant auth login            # Claude Console 로그인 (또는 ANTHROPIC_API_KEY)
venv/bin/python diane.py run --dry     # 모델 없이: 사진, 탐지기, 장부만
venv/bin/python diane.py run
cp deploy/diane.service ~/.config/systemd/user/ && systemctl --user enable --now diane
```

Sara의 카메라는 `--events`(이벤트 파일)와 `--recent`(최근 영상, 사진과 영상을 만들 메모리)로 돌아야 한다.
raptor에서는 12대가 `--recent 30m`, `SARA_RECENT_MB=2048`로 창 없이 돈다(2026-12-17).
