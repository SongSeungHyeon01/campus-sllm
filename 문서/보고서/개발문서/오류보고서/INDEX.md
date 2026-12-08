# 오류 보고서 목록

개발 중 실제로 만난 오류와 해결 과정입니다. 문서(요구사항 정의서·화면설계서) 수정 내역은 `문서/보고서/수정내역/`에 따로 있습니다.

- [2026-12-08] 자료에 있는 답을 근거로 못 가져옴 — 벡터 검색 폭(ef_search 100) 부족, 장학공지 최근 60건만 수집, 연락처 질문에 첨부 조각만 감, 학생 말≠학교 용어 (해결됨: ef 400, 장학공지 학년도 시작까지, 같은 공지의 번호 조각, 용어 붙이기) → 2026-12-08_retrieval-misses-hnsw-and-scholarship-window.md
- [2026-12-07] 학과 링크를 물었는데 다우기술·학과 홈페이지 공지가 출처로 나옴 — 출처가 답에 쓴 근거가 아니라 모델에 넘긴 근거 3개 전부였음 (해결됨: 답과 겹치는 근거만 출처로) → 2026-12-07_unused-context-shown-as-source.md
- [2026-12-07] 첨부 PDF 내용을 물으면 정보 없음 — PDF 학습 문제가 아니라 검색·근거 고르기 결함 7가지(기숙사/생활관 말 차이, 재게시본을 새 판으로 착각, 같은 본문 중복, 옛 판 섞임, 금액 부분 비교, FAQ 오연결 등) + 일부 가린 개인정보 첨부 7개 (해결됨, 일부 남음) → 2026-12-07_attachment-questions-not-answered.md
- [2026-12-07] 계절학기 환불을 정규학기 날짜로 답함 + 이어서 묻는 질문을 따로 찾음 — 계절학기 환불 기준이 첨부에만 있음·sLLM 오독, 채팅이 앞 질문을 안 보냄 (해결됨: 안내문 기준을 코드가 답함, 앞 질문을 함께 보내 합쳐서 찾음) → 2026-12-07_season-refund-and-followup.md
- [2026-12-07] '영동 학식'을 물었는데 아산 식단이 나옴 — 앱에서 고른 캠퍼스가 질문의 캠퍼스 이름보다 우선함 (해결됨: 질문에 캠퍼스 이름이 하나 있으면 그것을 따름) → 2026-12-07_cafeteria-campus-in-question-ignored.md
- [2026-12-06] 첨부파일 수집 중 HWP 글자에서 UnicodeEncodeError가 나 공지 수집이 실패함 — HWP 글자를 chr()로 하나씩 만들어 surrogate 쌍이 깨짐 (해결됨: utf-16le로 한 번에 풀기 + 시험 추가) → 2026-12-06_hwp-surrogate-encode-error.md
- [2026-12-01] 학교 페이지에 있는 이번 주 식단을 "아직 올라오지 않았습니다"라고 답함 — 수집 자료로만 답함 + 예약 재수집이 중간에 끊김 (해결됨: 수집 자료에 없으면 학교 페이지를 바로 확인, 예약 작업을 pythonw로) → 2026-12-01_cafeteria-stale-menu.md
- [2026-11-25] Figma MCP 호출이 Starter 플랜 한도에 걸려 화면 수정이 멈춤 — 플랜 호출 한도 소진 (우회함: Figma에서 직접 수정) → 2026-11-25_figma-mcp-starter-call-limit.md
- [2026-11-20] 사이트 전체 수집에 학생이 쓴 복학 신청 글·학번이 든 제목이 가림 없이 들어감 — 학생 게시판을 주소 이름으로만 판단 (해결됨: 해당 게시판 수집 제외, 95건 삭제) → 2026-11-20_student-posts-crawled.md
- [2026-11-10] 다른 표현의 근거없음 답이 답변 대기에 안 올라감 + 빈 연락처 '010-'·맺음말 노출 — 판정 문구 목록·후처리 부족 (해결됨) → 2026-11-10_not-found-phrase-and-answer-cleanup.md
- [2026-11-10] Kanana-2 다운로드가 64MB에서 멈춤 — Xet 전송 문제로 추정 (우회함: HF_HUB_DISABLE_XET=1) → 2026-11-10_hf-download-stall-xet.md
- [2026-10-12] '가장 빠른 버스'에 08:00 대신 10:15 — 시간표 청크 일부만 검색 + 현재 시각 없음 + 2B 모델의 시간 비교 한계 (해결됨: 시간표 조회는 코드가 답함) → 2026-10-12_bus-next-departure-wrong.md
- [2026-10-12] Git Bash curl 한글 깨짐 — 시험 도구 인코딩 문제, 서버는 정상 (우회함) → 2026-10-12_curl-korean-encoding.md
- [2026-10-12] Android 빌드 실패 — JBR Java 25 / local.properties 경로 이스케이프 (해결됨) → 2026-10-12_android-build-jdk25-sdk-path.md
- [2026-10-12] sLLM 느림·오답 — VRAM 부족, 학사일정 월별 청크, 근거 기준값 (해결됨, 한계 일부 남음) → 2026-10-12_gpu-vram-slow-and-wrong-answers.md
- [2026-10-12] FAQ 등록 직후 500 — Chroma "Nothing found on disk" (우회함: SQLite로 이동) → 2026-10-12_chroma-hnsw-nothing-on-disk.md
- [2026-10-12] 서버 시작 실패 — transformers 5.x가 Kanana 설정 거부 (해결됨: transformers 4.x 고정) → 2026-10-12_transformers5-kanana-config.md
