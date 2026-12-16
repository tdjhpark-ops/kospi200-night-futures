# 시안 파일 읽는 법

`Main.dc.html`은 claude.ai 디자인 캔버스용 형식이라 브라우저에서 그대로는 열리지 않습니다. 구현 참고용 원본입니다.

- `<x-dc>` 안의 마크업 = 화면 구조와 스타일(인라인 style 값이 확정 디자인)
- `{{name}}` = 아래 `<script type="text/x-dc">`의 `renderVals()`가 돌려주는 값
- `<sc-for list="{{items}}" as="item">` = 반복, `<sc-if>` = 조건
- `renderVals()` 안에 차트 계산 로직이 있음: y축 자동 범위, 1포인트 눈금, 1시간 x축, 목표선 필터, 현재가 배지 위치, 시세 목록·스파크라인, 추정가 구성 막대
- `componentDidMount()`의 setInterval = 1초마다 샘플 데이터 갱신 (실제로는 웹소켓 수신으로 대체)

실제 구현은 일반 HTML/JS(또는 React) + TradingView Lightweight Charts로 다시 만들면 됩니다.
