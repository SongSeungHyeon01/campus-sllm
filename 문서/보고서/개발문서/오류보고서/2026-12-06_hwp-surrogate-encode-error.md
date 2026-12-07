# 첨부파일 수집 중 HWP 글자에서 UnicodeEncodeError가 나 공지 수집 전체가 실패함

- **발생 시각**: 2026-12-06
- **위치**: `ask-campus/src/ingest/attachments.py` (`_hwp_para`), 매일 수집 `scripts/refresh.py daily`의 `src.ingest.run` 단계
- **상태**: 해결됨

## 증상
첨부파일 본문 수집을 넣고 처음 돌린 매일 수집에서 공지 수집이 3분 만에 실패했다. `data/logs/refresh.log`:

```
2026-12-06 20:45:47 src.ingest.run --notice-pages 6: 실패   동아리: 청크 20개
2026-12-06 20:45:47   UnicodeEncodeError: 'utf-8' codec can't encode characters in position 312-313: surrogates not allowed
```

공지 수집이 실패하면 수집기는 이전 `chunks.jsonl`을 그대로 둔다. 그래서 자료가 망가지지는 않았지만, 공지와 첨부는 새로 들어가지 않았다.

## 원인 조사
- 오류 위치(position 312-313, 두 글자)와 'surrogates' 문구로 보아, UTF-16 surrogate 쌍이 짝 없이 문자열에 들어간 것으로 봤다.
- 첨부 형식 가운데 글자를 UTF-16 코드 단위로 직접 다루는 것은 HWP 파서뿐이다. PDF·DOCX·HWPX는 라이브러리나 XML이 문자열을 만들어 준다.
- `_hwp_para`는 2바이트씩 읽어 `chr(c)`로 한 글자씩 만들고 있었다. 한자 확장이나 일부 기호처럼 2칸(4바이트)을 쓰는 문자는 이렇게 하면 짝 없는 surrogate 두 개가 된다. 이것을 `json.dumps` 결과로 파일에 쓰는 순간 utf-8 인코딩이 실패한다.
- 같은 오류가 사이트 수집(`run_site`)에서 났다면 `_crawl`의 예외 처리 때문에 그 페이지만 조용히 건너뛰었을 것이다. 그래서 수집을 멈추고 고친 뒤 처음부터 다시 돌렸다.

## 근본 원인
HWP 문단 글자(HWPTAG_PARA_TEXT)를 코드 단위마다 `chr()`로 바꿔 UTF-16 surrogate 쌍을 깨뜨렸다.

## 해결 방법
- `_hwp_para`: 제어 문자가 아닌 글자가 이어지는 구간을 바이트로 모아 `decode("utf-16le")`로 한 번에 푼다.
- `_read`: 어느 형식이든 남은 짝 없는 surrogate(`[\ud800-\udfff]`)는 지우고 저장한다.
- 시험 `scripts/test_attachments.py::test_hwp_para_surrogate_pair`를 추가했다. '가𠀀나'가 그대로 나오고 utf-8로 저장되는지 확인한다. 시험 8개는 모두 통과했다.
- 멈춘 수집(작업 ID bu34prj84)을 정리하고, 남은 `refresh.pid`를 지운 뒤 매일 수집을 다시 시작했다.

## 재발 방지
- 바이트에서 직접 글자를 만드는 파서를 새로 쓸 때는 surrogate 쌍(4바이트 문자)이 든 시험을 함께 넣는다.
- 수집기는 파일 끝에서만 결과를 덮어쓰므로 실패해도 이전 자료가 남는다. 다만 `refresh.log`의 '실패' 줄을 확인해야 알 수 있다.
