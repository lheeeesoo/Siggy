const chart = document.getElementById("siggy-candles");
const {index: dates, columns, data: rows} = source;
const firstEdge = -0.8;
const lastEdge = rows.length - 0.2;
const initialRange = [settings.first - 0.8, lastEdge];
const config = {displayModeBar: false, scrollZoom: false, doubleClick: "reset", responsive: true};
const formatPrice = new Intl.NumberFormat("ko-KR");
const averageColumns = columns
    .map((name, column) => ({name, column, color: settings.averages[name.slice(2)]}))
    .filter(average => average.color);
const signalColumn = columns.indexOf("signal");
const latestClose = rows.at(-1)[3];

function clampRange([left, right]) {
    const width = Math.min(right - left, lastEdge - firstEdge);
    const start = Math.max(firstEdge, Math.min(left, lastEdge - width));
    return [start, start + width];
}

function buildChart(range) {
    const [left, right] = range;
    // A drag can move one viewport at a time. Keep its neighboring candles ready.
    const buffer = Math.ceil(right - left) + 1;
    const visibleStart = Math.max(0, Math.ceil(left));
    const visibleEnd = Math.min(rows.length, Math.floor(right) + 1);
    const start = Math.max(0, visibleStart - buffer);
    const end = Math.min(rows.length, visibleEnd + buffer);
    const candles = rows.slice(start, end);
    const x = candles.map((_, index) => start + index);
    const traces = [{
        type: "candlestick", x,
        open: candles.map(row => row[0]), high: candles.map(row => row[1]),
        low: candles.map(row => row[2]), close: candles.map(row => row[3]),
        increasing: {line: {color: "#16A34A"}}, decreasing: {line: {color: "#DC2626"}},
        hoverinfo: "text",
        text: candles.map(([open, high, low, close], i) =>
            `${dates[x[i]]}<br>시가 ${formatPrice.format(open)} · 고가 ${formatPrice.format(high)}` +
            `<br>저가 ${formatPrice.format(low)} · 종가 ${formatPrice.format(close)}`),
    }];
    for (const average of averageColumns) {
        traces.push({
            type: "scatter", mode: "lines", x, y: candles.map(row => row[average.column]),
            line: {color: average.color, width: 1.4}, name: average.name,
            customdata: dates.slice(start, end), hovertemplate: "%{customdata} · %{y:,.0f}원",
        });
    }

    const annotations = [];
    for (const [i, row] of candles.entries()) {
        const signal = row[signalColumn];
        if (!signal) continue;
        const long = signal > 0;
        const color = long ? settings.long : settings.short;
        const label = long ? "비중 확대" : signal === -2 ? "전량 매도" : "비중 축소";
        annotations.push({
            x: x[i], y: long ? row[2] : row[1], text: long ? "L" : "S",
            showarrow: true, arrowhead: 2, arrowsize: 0.8, arrowwidth: 1.3,
            arrowcolor: color, ax: 0, ay: long ? 18 : -18,
            bgcolor: color, borderpad: 2, font: {color: "#fff", size: 10},
            hovertext: `${dates[x[i]]} · ${label}`,
        });
    }

    const visible = rows.slice(visibleStart, visibleEnd);
    const values = visible.flatMap(row => [row[1], row[2], ...averageColumns.map(avg => row[avg.column])])
        .filter(Number.isFinite);
    const low = Math.min(...values);
    const high = Math.max(...values);
    const padding = Math.max((high - low) * 0.16, high * 0.015);
    const tickStep = Math.max(1, Math.ceil((visibleEnd - visibleStart) / 7));
    const ticks = x.filter(i => i % tickStep === 0);
    const showClose = latestClose >= low - padding && latestClose <= high + padding;
    if (showClose) {
        annotations.push({
            x: 1, xref: "paper", y: latestClose, xanchor: "left", text: formatPrice.format(latestClose),
            showarrow: false, bgcolor: "#14202B", font: {color: "#fff"},
        });
    }
    return {
        traces,
        layout: {
            height: 310, margin: {l: 8, r: 68, t: 12, b: 28}, dragmode: "pan",
            font: {color: "#3D4855"}, showlegend: false, annotations,
            shapes: showClose ? [{
                type: "line", xref: "paper", x0: 0, x1: 1, y0: latestClose, y1: latestClose,
                line: {color: "#3D4855", dash: "dot", width: 1},
            }] : [],
            xaxis: {
                type: "linear", range, minallowed: firstEdge, maxallowed: lastEdge,
                tickvals: ticks, ticktext: ticks.map(i => dates[i].slice(2)),
                rangeslider: {visible: false}, showgrid: false, zeroline: false,
            },
            yaxis: {
                side: "right", range: [low - padding, high + padding], tickformat: ",",
                gridcolor: "#E6EBF0", zeroline: false, fixedrange: true,
            },
        },
    };
}

const initial = buildChart(initialRange);
Plotly.newPlot(chart, initial.traces, initial.layout, config).then(() => {
    // Plotly pans the mounted traces while dragging. Replace the window only on release.
    chart.on("plotly_relayout", event => {
        if (!Object.keys(event).some(key => key.startsWith("xaxis."))) return;
        const range = event["xaxis.autorange"] ? initialRange : clampRange(chart.layout.xaxis.range);
        const next = buildChart(range);
        Plotly.react(chart, next.traces, next.layout, config);
    });
});
