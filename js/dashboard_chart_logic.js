let liveChartInstance = null;
let userHasZoomed = false;
let manualCsvUrl = null;
let refreshIntervalSeconds = 5;
let refreshTicker = null;
let countdownValue = 5;
let currentDiagnosisBands = [];

const DIAG_BAND_COLORS = {
    TOTAL_DOWN: 'rgba(255, 50, 50, 0.20)',
    WAN_DOWN: 'rgba(255, 165, 0, 0.20)',
    LOCAL_DOWN: 'rgba(255, 220, 0, 0.20)',
    PARTIAL_DOWN: 'rgba(180, 80, 255, 0.20)'
};

const DIAG_BADGE_LABELS = {
    ALL_OK: { text: '🟢 Rete OK', color: 'lightgreen' },
    TOTAL_DOWN: { text: '🔴 Total Down (ISP + Locale)', color: '#ff6b6b' },
    WAN_DOWN: { text: '🟠 WAN Down (ISP)', color: '#ffa94d' },
    LOCAL_DOWN: { text: '🟡 Local Down (Router/Switch)', color: '#ffd43b' },
    PARTIAL_DOWN: { text: '🟣 Partial Down', color: '#da77f2' }
};

function escapeHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function getTodayDateString() {
    const now = new Date();
    return now.getFullYear() + '-' +
        String(now.getMonth() + 1).padStart(2, '0') + '-' +
        String(now.getDate()).padStart(2, '0');
}

function getStatusBadge(uptime) {
    const num = parseFloat(uptime);
    if (num >= 95) return "🟢";
    if (num >= 75) return "🟡";
    return "🔴";
}

function createLinearGradientForChart(ctx, colorStart, colorEnd) {
    const gradient = ctx.createLinearGradient(0, 0, 0, 400);
    gradient.addColorStop(0, colorStart);
    gradient.addColorStop(1, colorEnd);
    return gradient;
}

// Plugin inline per disegnare bande verticali di diagnosi anche per singoli cicli di down
const diagnosisBandsPlugin = {
    id: 'diagnosisBands',
    beforeDatasetsDraw(chart) {
        if (!currentDiagnosisBands || currentDiagnosisBands.length === 0) return;
        const { ctx, chartArea, scales } = chart;
        const xScale = scales.x;
        if (!xScale || !chartArea) return;

        ctx.save();
        ctx.beginPath();
        ctx.rect(chartArea.left, chartArea.top, chartArea.width, chartArea.height);
        ctx.clip();

        const labels = chart.data.labels || [];
        for (let i = 0; i < currentDiagnosisBands.length; i++) {
            const band = currentDiagnosisBands[i];
            const color = DIAG_BAND_COLORS[band.type];
            if (!color) continue;

            const tsMs = moment(band.ts, 'YYYY-MM-DD HH:mm:ss').valueOf();
            if (isNaN(tsMs)) continue;
            const centerX = xScale.getPixelForValue(tsMs);

            let halfWidth = 4;
            if (labels.length > 1) {
                const idx = band.index;
                const prevMs = idx > 0 ? moment(labels[idx - 1], 'YYYY-MM-DD HH:mm:ss').valueOf() : null;
                const nextMs = idx < labels.length - 1 ? moment(labels[idx + 1], 'YYYY-MM-DD HH:mm:ss').valueOf() : null;
                const distLeft = prevMs !== null ? Math.abs(centerX - xScale.getPixelForValue(prevMs)) / 2 : null;
                const distRight = nextMs !== null ? Math.abs(xScale.getPixelForValue(nextMs) - centerX) / 2 : null;
                const computed = Math.min(distLeft || distRight || 6, distRight || distLeft || 6);
                halfWidth = Math.max(3, Math.min(computed, 40));
            }

            ctx.fillStyle = color;
            ctx.fillRect(centerX - halfWidth, chartArea.top, halfWidth * 2, chartArea.height);
        }
        ctx.restore();
    }
};

function updateLiveStatusUI(data) {
    const webServerStatusEl = document.getElementById('webServerStatus');
    const statusMessage = document.getElementById('statusMessage');
    const configSection = document.getElementById('configSection');

    const isRunning = data && (data.status === 'running' || data.monitoring === true);

    if (webServerStatusEl) {
        if (isRunning) {
            webServerStatusEl.textContent = 'Online';
            webServerStatusEl.style.color = 'lightgreen';
        } else {
            webServerStatusEl.textContent = 'Standby';
            webServerStatusEl.style.color = 'orange';
        }
    }

    if (statusMessage) {
        if (isRunning) {
            const modeLabel = data.mode === 'console' ? 'Running (Terminal)' : 'Running';
            statusMessage.textContent = modeLabel;
            statusMessage.style.color = 'lightgreen';
        } else {
            statusMessage.textContent = 'Stopped';
            statusMessage.style.color = 'orange';
        }
    }

    if (typeof toggleConfigUI === 'function') {
        toggleConfigUI(!isRunning);
    }

    if (isRunning && configSection && configSection.classList.contains('config-visible')) {
        configSection.classList.remove('config-visible');
    }

    // Sincronizza il refresh automatico con lo stato reale (solo se in modalità Live)
    if (!manualCsvUrl) {
        if (isRunning && !refreshTicker) {
            startRefreshCycle();
        } else if (!isRunning && refreshTicker) {
            stopRefreshCycle();
        }
        if (data && data.lastCycle && data.lastCycle.diagnosis) {
            updateLiveDiagnosisBadge(data.lastCycle.diagnosis);
        }
    }
}

window.openLogsFolder = async function() {
    try {
        await fetch('/api/open_logs', { method: 'POST' });
    } catch (e) {
        console.error('Impossibile aprire la cartella logs:', e);
    }
};

async function checkStatus() {
    try {
        const response = await fetch('/status');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (data.intervalSeconds && data.intervalSeconds >= 1) {
            refreshIntervalSeconds = data.intervalSeconds;
        }
        updateLiveStatusUI(data);
        return data;
    } catch (error) {
        console.error('Error fetching status:', error);
        const webServerStatusEl = document.getElementById('webServerStatus');
        const statusMessage = document.getElementById('statusMessage');
        if (webServerStatusEl) {
            webServerStatusEl.textContent = 'OFF';
            webServerStatusEl.style.color = 'red';
        }
        if (statusMessage) {
            statusMessage.textContent = 'Server unreachable';
            statusMessage.style.color = 'red';
        }
        stopRefreshCycle();
        return null;
    }
}

window.sendCommand = async function(command) {
    const notice = document.getElementById('startupNotice');
    const noticeTextEl = notice ? notice.querySelector('.notice-text') : null;

    if (notice && noticeTextEl) {
        notice.classList.remove('start', 'stop');
        if (command === 'start_hidden' || command === 'start_console') {
            notice.classList.add('start');
            noticeTextEl.innerHTML = 'Avvio del monitoraggio in corso...';
            notice.style.display = 'flex';
        } else if (command === 'stop_logging') {
            notice.classList.add('stop');
            noticeTextEl.innerHTML = 'Arresto del monitoraggio in corso...';
            notice.style.display = 'flex';
        } else {
            notice.style.display = 'none';
        }
    }

    try {
        const response = await fetch('/command', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ command: command })
        });
        const data = await response.json().catch(() => ({}));

        if (!response.ok || !data.success) {
            if (notice) notice.style.display = 'none';
            alert(`Command failed: ${data.message || response.statusText}`);
            return;
        }

        if (command === 'shutdown') {
            stopRefreshCycle();
            if (notice) notice.style.display = 'none';
            const webServerStatusEl = document.getElementById('webServerStatus');
            const statusMessage = document.getElementById('statusMessage');
            if (webServerStatusEl) { webServerStatusEl.textContent = 'OFF'; webServerStatusEl.style.color = 'red'; }
            if (statusMessage) { statusMessage.textContent = 'Server shut down'; statusMessage.style.color = 'red'; }
            return;
        }

        const expectedRunning = (command === 'start_hidden' || command === 'start_console');
        // Attende conferma reale dallo stato (max ~5s) invece di ricaricare ciecamente dopo 10s
        for (let attempt = 0; attempt < 12; attempt++) {
            await new Promise(r => setTimeout(r, 400));
            const s = await checkStatus();
            if (s && s.monitoring === expectedRunning) {
                break;
            }
        }

        if (expectedRunning) {
            await populateCsvSelector();
            await window.updateLiveChartData();
            if (!manualCsvUrl) startRefreshCycle();
        } else if (command === 'stop_logging') {
            stopRefreshCycle();
            await window.updateLiveChartData();
        }
    } catch (error) {
        console.error('Error sending command:', error);
        alert('Error communicating with server. Make sure server is running.');
    } finally {
        if (notice) {
            notice.style.display = 'none';
            notice.classList.remove('start', 'stop');
        }
    }
};

// Parser CSV RFC-4180 (supporta campi tra virgolette con virgole interne)
function splitCsvLine(line) {
    const result = [];
    let current = '';
    let inQuotes = false;
    for (let i = 0; i < line.length; i++) {
        const ch = line[i];
        if (inQuotes) {
            if (ch === '"') {
                if (i + 1 < line.length && line[i + 1] === '"') {
                    current += '"';
                    i++;
                } else {
                    inQuotes = false;
                }
            } else {
                current += ch;
            }
        } else if (ch === '"') {
            inQuotes = true;
        } else if (ch === ',') {
            result.push(current.trim());
            current = '';
        } else {
            current += ch;
        }
    }
    result.push(current.trim());
    return result;
}

function parseCsvData(csvString) {
    const lines = csvString.trim().split(/\r?\n/);
    if (lines.length < 2) {
        return null;
    }

    const headers = splitCsvLine(lines[0]);
    const parsedData = [];

    for (let i = 1; i < lines.length; i++) {
        if (!lines[i].trim()) continue;
        const values = splitCsvLine(lines[i]);
        if (values.length < 4 || values.every(v => v === '')) continue;

        const row = {};
        for (let j = 0; j < headers.length; j++) {
            row[headers[j]] = values[j] !== undefined ? values[j] : '';
        }
        parsedData.push(row);
    }
    return parsedData;
}

function prepareChartData(parsedData) {
    if (!parsedData || parsedData.length === 0) {
        return { labels: [], datasets: [], customLegendHtml: '', diagnosisBands: [], latestDiagnosis: null };
    }

    const labelSet = new Set();
    const hostMap = new Map(); // host -> Map(ts -> {status, latency})
    const diagnosisPerTimestamp = new Map();

    for (let i = 0; i < parsedData.length; i++) {
        const row = parsedData[i];
        const timestamp = row.Timestamp;
        const host = row.Host;
        const status = row.Status;
        const latency = parseFloat(row.LatencyMs);
        const diagnosis = row.Diagnosis || "ALL_OK";

        if (!timestamp || !host) continue;

        labelSet.add(timestamp);
        if (diagnosis !== "ALL_OK") {
            diagnosisPerTimestamp.set(timestamp, diagnosis);
        }

        if (!hostMap.has(host)) {
            hostMap.set(host, new Map());
        }
        hostMap.get(host).set(timestamp, {
            status: status === "UPLINK OK" ? 1 : 0,
            latency: isNaN(latency) ? null : latency
        });
    }

    const labels = Array.from(labelSet).sort();
    const diagnosisBands = [];
    for (let i = 0; i < labels.length; i++) {
        const ts = labels[i];
        const diag = diagnosisPerTimestamp.get(ts);
        if (diag) {
            diagnosisBands.push({ index: i, ts, type: diag });
        }
    }

    const latestTs = labels.length > 0 ? labels[labels.length - 1] : null;
    const latestDiagnosis = latestTs ? (diagnosisPerTimestamp.get(latestTs) || 'ALL_OK') : null;

    const chartDatasets = [];
    const customLegendHtmlArray = [];

    const statusColors = ['#00C853', '#2196F3', '#FF4081', '#FFC107', '#E91E63', '#9C27B0', '#00BCD4'];
    const latencyColors = ['#009624', '#3F51B5', '#C51162', '#FF9800', '#D32F2F', '#7B1FA2', '#0097A7'];

    const ctx = document.getElementById('liveChart').getContext('2d');
    const sortedUniqueHosts = Array.from(hostMap.keys()).sort();
    let datasetIndex = 0;

    for (let hIdx = 0; hIdx < sortedUniqueHosts.length; hIdx++) {
        const hostName = sortedUniqueHosts[hIdx];
        const tsData = hostMap.get(hostName);
        const statusData = new Array(labels.length);
        const latencyData = new Array(labels.length);

        for (let i = 0; i < labels.length; i++) {
            const entry = tsData.get(labels[i]);
            if (entry) {
                statusData[i] = entry.status;
                latencyData[i] = entry.latency;
            } else {
                statusData[i] = null;
                latencyData[i] = null;
            }
        }

        const colorIdx = hIdx % statusColors.length;
        const safeHostName = escapeHtml(hostName);

        const statusLineColor = statusColors[colorIdx];
        const statusGradient = createLinearGradientForChart(
            ctx,
            Chart.helpers.color(statusLineColor).alpha(0.35).rgbString(),
            Chart.helpers.color(statusLineColor).alpha(0.0).rgbString()
        );

        chartDatasets.push({
            label: `${hostName} Status`,
            data: statusData,
            borderColor: statusLineColor,
            backgroundColor: statusGradient,
            borderWidth: 2.5,
            pointRadius: 0,
            tension: 0.25,
            fill: true,
            spanGaps: false,
            yAxisID: 'y-status'
        });

        customLegendHtmlArray.push(`
            <div class="legend-group">
                <div class="legend-item" data-label="${safeHostName} Status" onclick="toggleDataset(event, ${datasetIndex})">
                    <span class="legend-color-box" style="background-color: ${statusLineColor}"></span>
                    <span>${safeHostName} (UpLink)</span>
                </div>
        `);
        datasetIndex++;

        const latencyLineColor = latencyColors[colorIdx];
        chartDatasets.push({
            label: `${hostName} Latency (ms)`,
            data: latencyData,
            borderColor: latencyLineColor,
            backgroundColor: 'transparent',
            borderWidth: 2.5,
            pointRadius: 0,
            tension: 0.35,
            fill: false,
            borderDash: [5, 5],
            spanGaps: false,
            yAxisID: 'y-latency'
        });

        customLegendHtmlArray.push(`
                <div class="legend-item latency" data-label="${safeHostName} Latency (ms)" onclick="toggleDataset(event, ${datasetIndex})">
                    <span class="legend-color-box dashed" style="border-color: ${latencyLineColor}"></span>
                    <span>${safeHostName} (Latency)</span>
                </div>
            </div>
        `);
        datasetIndex++;
    }

    return {
        labels,
        datasets: chartDatasets,
        customLegendHtml: customLegendHtmlArray.join(''),
        diagnosisBands,
        latestDiagnosis
    };
}

function updateUptimeSummary(parsedData) {
    const uptimeSummaryElement = document.getElementById('uptime-summary');
    if (!uptimeSummaryElement) return;

    const hostStats = {};
    for (let i = 0; i < parsedData.length; i++) {
        const row = parsedData[i];
        const host = row.Host;
        const status = row.Status;
        const latency = parseFloat(row.LatencyMs);
        if (!host) continue;

        if (!hostStats[host]) {
            hostStats[host] = {
                total: 0,
                up: 0,
                latSum: 0,
                latCount: 0,
                lastStatus: status,
                lastLatency: isNaN(latency) ? null : latency
            };
        }
        const st = hostStats[host];
        st.total++;
        if (status === "UPLINK OK") st.up++;
        if (!isNaN(latency)) {
            st.latSum += latency;
            st.latCount++;
        }
        st.lastStatus = status;
        st.lastLatency = isNaN(latency) ? null : latency;
    }

    let summaryHtml = '';
    const sortedHosts = Object.keys(hostStats).sort();
    for (const hostName of sortedHosts) {
        const st = hostStats[hostName];
        const uptimePercentage = st.total > 0 ? ((st.up / st.total) * 100).toFixed(2) : '0.00';
        const avgLatency = st.latCount > 0 ? (st.latSum / st.latCount).toFixed(1) : 'N/A';
        const downCount = st.total - st.up;
        const isCurrentlyUp = st.lastStatus === 'UPLINK OK';
        const lastLatText = st.lastLatency !== null ? `${st.lastLatency} ms` : 'N/A';

        summaryHtml += `
            <div class="uptime-item">
                <div><strong>${escapeHtml(hostName)}</strong> <span class="status-badge">${getStatusBadge(uptimePercentage)}</span></div>
                <div style="font-size:0.88em; margin-top:4px;">
                    Uptime: <strong>${uptimePercentage}%</strong> |
                    Now: <span style="color:${isCurrentlyUp ? 'lightgreen' : '#ff6b6b'}; font-weight:bold;">${isCurrentlyUp ? 'UP' : 'DOWN'}</span> (${lastLatText})
                </div>
                <div style="font-size:0.82em; opacity:0.85; margin-top:2px;">
                    Avg: ${avgLatency} ms | Down: <span style="color:${downCount > 0 ? '#ff6b6b' : 'lightgreen'}">${downCount}</span>
                </div>
            </div>`;
    }
    uptimeSummaryElement.innerHTML = summaryHtml;
}

function updateLiveDiagnosisBadge(latestDiagnosis) {
    const badge = document.getElementById('liveDiagnosisBadge');
    if (!badge) return;
    if (!latestDiagnosis || !DIAG_BADGE_LABELS[latestDiagnosis]) {
        badge.style.display = 'none';
        return;
    }
    const info = DIAG_BADGE_LABELS[latestDiagnosis];
    badge.textContent = info.text;
    badge.style.color = info.color;
    badge.style.display = 'inline-block';
}

function saveChartState(chartInstance) {
    if (!chartInstance) return;
    const hiddenByLabel = {};
    chartInstance.data.datasets.forEach((ds, index) => {
        if (ds.label) {
            hiddenByLabel[ds.label] = !chartInstance.isDatasetVisible(index);
        }
    });
    localStorage.setItem("chartState", JSON.stringify({ hiddenByLabel }));
}

function restoreChartState(chartInstance) {
    if (!chartInstance) return;
    const saved = localStorage.getItem("chartState");
    if (!saved) return;

    try {
        const state = JSON.parse(saved);
        const hiddenByLabel = state.hiddenByLabel || {};

        chartInstance.data.datasets.forEach((ds, index) => {
            if (ds.label && Object.prototype.hasOwnProperty.call(hiddenByLabel, ds.label)) {
                const isHidden = !!hiddenByLabel[ds.label];
                chartInstance.setDatasetVisibility(index, !isHidden);
            }
        });

        document.querySelectorAll('#customLegend .legend-item').forEach(el => {
            const lbl = el.getAttribute('data-label');
            if (lbl && Object.prototype.hasOwnProperty.call(hiddenByLabel, lbl)) {
                el.classList.toggle('hidden', !!hiddenByLabel[lbl]);
            }
        });
    } catch (e) {
        console.error("Error restoring chart state:", e);
        localStorage.removeItem("chartState");
    }
}

window.toggleDataset = function(event, index) {
    event.stopPropagation();
    if (!liveChartInstance) return;
    const isVisible = liveChartInstance.isDatasetVisible(index);
    liveChartInstance.setDatasetVisibility(index, !isVisible);
    liveChartInstance.update();

    event.currentTarget.classList.toggle('hidden', isVisible);
    saveChartState(liveChartInstance);
};

function initializeLiveChart() {
    const ctx = document.getElementById('liveChart');
    if (!ctx) return;
    const context = ctx.getContext('2d');
    const currentTheme = localStorage.getItem("theme") || "dark";

    liveChartInstance = new Chart(context, {
        type: 'line',
        data: { labels: [], datasets: [] },
        plugins: [diagnosisBandsPlugin],
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            stacked: false,
            scales: {
                x: {
                    type: 'time',
                    time: {
                        unit: 'second',
                        tooltipFormat: 'yyyy-MM-dd HH:mm:ss',
                        displayFormats: { second: 'HH:mm:ss', minute: 'HH:mm', hour: 'HH:mm' }
                    },
                    offset: false,
                    bounds: 'ticks',
                    min: undefined,
                    max: undefined,
                    title: { display: true, text: 'Timestamp', color: currentTheme === 'dark' ? '#aaa' : '#444' },
                    ticks: { color: currentTheme === 'dark' ? 'darkgray' : '#333', maxRotation: 0, autoSkip: true },
                    grid: { color: currentTheme === 'dark' ? 'rgba(100,100,100,0.3)' : 'rgba(0,0,0,0.1)' }
                },
                'y-latency': {
                    type: 'linear',
                    position: 'right',
                    beginAtZero: true,
                    title: { display: true, text: 'Latency (ms)', color: currentTheme === 'dark' ? '#aaa' : '#444' },
                    ticks: { color: currentTheme === 'dark' ? 'darkgray' : '#333' },
                    grid: { color: currentTheme === 'dark' ? 'rgba(100,100,100,0.3)' : 'rgba(0,0,0,0.1)' }
                },
                'y-status': {
                    type: 'linear',
                    position: 'left',
                    min: -0.1,
                    max: 1.1,
                    title: { display: true, text: 'Status', color: currentTheme === 'dark' ? '#aaa' : '#444' },
                    ticks: {
                        color: currentTheme === 'dark' ? 'darkgray' : '#333',
                        stepSize: 1,
                        callback: value => (value === 0 ? 'DOWN' : value === 1 ? 'UP' : '')
                    },
                    grid: {
                        drawOnChartArea: false,
                        color: currentTheme === 'dark' ? 'rgba(100,100,100,0.3)' : 'rgba(0,0,0,0.1)'
                    }
                }
            },
            plugins: {
                tooltip: { mode: 'index', intersect: false },
                zoom: {
                    pan: {
                        enabled: true,
                        mode: 'x',
                        onPanComplete: () => { userHasZoomed = true; }
                    },
                    zoom: {
                        wheel: { enabled: true },
                        pinch: { enabled: true },
                        mode: 'x',
                        onZoomComplete: () => { userHasZoomed = true; }
                    }
                },
                title: { display: false },
                legend: { display: false }
            },
            animation: { duration: 0 }
        }
    });
}

function clearChartDisplay(message, color = 'orange') {
    const chartMessage = document.getElementById('chartMessage');
    if (chartMessage) {
        chartMessage.textContent = message;
        chartMessage.style.color = color;
    }
    currentDiagnosisBands = [];
    if (liveChartInstance) {
        liveChartInstance.data.labels = [];
        liveChartInstance.data.datasets = [];
        liveChartInstance.update('none');
    }
    const customLegendDiv = document.getElementById('customLegend');
    if (customLegendDiv) customLegendDiv.innerHTML = '';
    const uptimeSummaryEl = document.getElementById('uptime-summary');
    if (uptimeSummaryEl) uptimeSummaryEl.innerHTML = '';
    updateLiveDiagnosisBadge(null);
}

window.updateLiveChartData = async function() {
    const today = getTodayDateString();
    const csvUrl = manualCsvUrl || `/logs/Log_data_${today}.csv`;
    const chartMessage = document.getElementById('chartMessage');

    let config;
    try {
        const responseConfig = await fetch('/config');
        config = await responseConfig.json();
    } catch (e) {
        console.error('Errore caricamento config:', e);
        clearChartDisplay("Error loading configuration for chart. Please check server.", 'red');
        return;
    }

    // Se stiamo visualizzando il log Live di oggi ma il CSV è disabilitato, informa l'utente
    if (!manualCsvUrl && !config.enableCsvLog) {
        clearChartDisplay("Logging .CSV is disabled in Config, so the live chart is not available.", 'orange');
        return;
    }

    try {
        const response = await fetch(csvUrl, { cache: 'no-store' });
        if (!response.ok) {
            if (response.status === 404) {
                clearChartDisplay(`Waiting for CSV data (${csvUrl}). Press Start to begin monitoring.`, 'orange');
            } else {
                clearChartDisplay(`Errore caricamento CSV (${response.status}).`, 'orange');
            }
            return;
        }

        const csvString = await response.text();
        const parsedData = parseCsvData(csvString);

        if (parsedData && parsedData.length > 0) {
            const { labels, datasets: newDatasets, customLegendHtml, diagnosisBands, latestDiagnosis } = prepareChartData(parsedData);
            currentDiagnosisBands = diagnosisBands;

            const customLegendDiv = document.getElementById('customLegend');
            if (customLegendDiv) {
                customLegendDiv.innerHTML = customLegendHtml;
            }

            liveChartInstance.data.labels = labels;
            liveChartInstance.data.datasets = newDatasets;

            if (!userHasZoomed) {
                liveChartInstance.options.scales.x.min = undefined;
                liveChartInstance.options.scales.x.max = undefined;
            }

            restoreChartState(liveChartInstance);
            liveChartInstance.update('none');

            updateUptimeSummary(parsedData);
            updateLiveDiagnosisBadge(latestDiagnosis);
            if (chartMessage) chartMessage.textContent = '';
        } else {
            clearChartDisplay('No valid data available in CSV yet. Waiting for samples...', 'orange');
        }
    } catch (error) {
        console.error('Error fetching or processing CSV data:', error);
        clearChartDisplay(`Error: ${error.message || 'Unknown error'}.`, 'red');
    }
};

window.resetZoom = function() {
    if (!liveChartInstance || !liveChartInstance.data.labels.length) return;
    userHasZoomed = false;
    liveChartInstance.options.scales.x.min = undefined;
    liveChartInstance.options.scales.x.max = undefined;
    liveChartInstance.update();
};

function applyGlobalTheme(theme) {
    document.documentElement.classList.toggle('light-theme', theme === 'light');
    document.body.className = theme + '-theme';

    const themeBtn = document.getElementById('toggleThemeBtn');
    if (themeBtn) {
        themeBtn.textContent = theme === 'dark' ? '☀️ Tema Chiaro' : '🌙 Tema Scuro';
    }

    if (liveChartInstance) {
        const textColor = theme === 'dark' ? 'darkgray' : '#333';
        const axisTitleColor = theme === 'dark' ? '#aaa' : '#444';
        const gridColor = theme === 'dark' ? 'rgba(100,100,100,0.3)' : 'rgba(0,0,0,0.1)';

        liveChartInstance.options.scales.x.ticks.color = textColor;
        liveChartInstance.options.scales.x.title.color = axisTitleColor;
        liveChartInstance.options.scales.x.grid.color = gridColor;

        liveChartInstance.options.scales['y-latency'].ticks.color = textColor;
        liveChartInstance.options.scales['y-latency'].title.color = axisTitleColor;
        liveChartInstance.options.scales['y-latency'].grid.color = gridColor;

        liveChartInstance.options.scales['y-status'].ticks.color = textColor;
        liveChartInstance.options.scales['y-status'].title.color = axisTitleColor;
        liveChartInstance.options.scales['y-status'].grid.color = gridColor;

        liveChartInstance.update('none');
    }
}

window.toggleTheme = function() {
    const currentTheme = localStorage.getItem("theme") || "dark";
    const newTheme = currentTheme === "dark" ? "light" : "dark";
    localStorage.setItem("theme", newTheme);
    applyGlobalTheme(newTheme);
};

function getSelectedDateOrToday() {
    const sel = document.getElementById('csvFileSelector');
    if (sel && sel.value) {
        const match = sel.value.match(/Log_data_(\d{4}-\d{2}-\d{2})\.csv/);
        if (match) return match[1];
    }
    return getTodayDateString();
}

window.exportLog = function(fileType) {
    const date = getSelectedDateOrToday();
    if (fileType === 'txt') {
        window.open(`/logs/Log_${date}.txt`, '_blank');
    } else if (fileType === 'csv') {
        window.open(`/logs/Log_data_${date}.csv`, '_blank');
    }
};

window.openSummaryReport = function() {
    const sel = document.getElementById('csvFileSelector');
    let dateParam = '';
    if (sel && sel.value) {
        const match = sel.value.match(/Log_data_(\d{4}-\d{2}-\d{2})\.csv/);
        if (match) dateParam = `?date=${match[1]}`;
    }
    window.open(`/report/summary${dateParam}`, '_blank');
};

async function populateCsvSelector() {
    try {
        const res = await fetch('/logs/list');
        const data = await res.json();
        const sel = document.getElementById('csvFileSelector');
        if (!sel) return;
        const previousVal = sel.value;
        sel.innerHTML = '<option value="">⟳ Live (oggi)</option>';
        (data.files || []).forEach(f => {
            const opt = document.createElement('option');
            opt.value = `/logs/${f}`;
            const match = f.match(/Log_data_(\d{4}-\d{2}-\d{2})\.csv/);
            opt.textContent = match ? `📅 ${match[1]}` : f;
            sel.appendChild(opt);
        });
        if (previousVal && Array.from(sel.options).some(o => o.value === previousVal)) {
            sel.value = previousVal;
        }
    } catch (e) {
        console.warn('Impossibile caricare lista CSV:', e);
    }
}

window.loadSelectedCsv = async function() {
    const sel = document.getElementById('csvFileSelector');
    const msg = document.getElementById('csvSelectorMsg');
    manualCsvUrl = sel.value || null;
    userHasZoomed = false;

    if (manualCsvUrl) {
        stopRefreshCycle();
        if (msg) msg.textContent = 'Caricamento...';
        await window.updateLiveChartData();
        if (msg) msg.textContent = '✅ Log storico (auto-refresh in pausa)';
    } else {
        if (msg) msg.textContent = '';
        await window.updateLiveChartData();
        const s = await checkStatus();
        if (s && s.monitoring) {
            startRefreshCycle();
        }
    }
};

window.refreshAllNow = async function() {
    await populateCsvSelector();
    await checkStatus();
    await window.updateLiveChartData();
};

function stopRefreshCycle() {
    if (refreshTicker) {
        clearInterval(refreshTicker);
        refreshTicker = null;
    }
    const countdownEl = document.getElementById('refreshCountdown');
    if (countdownEl) countdownEl.textContent = '--';
}

function startRefreshCycle() {
    stopRefreshCycle();
    if (manualCsvUrl) return;
    countdownValue = refreshIntervalSeconds;
    const countdownEl = document.getElementById('refreshCountdown');
    if (countdownEl) countdownEl.textContent = countdownValue;

    refreshTicker = setInterval(() => {
        countdownValue--;
        if (countdownEl) countdownEl.textContent = Math.max(0, countdownValue);
        if (countdownValue <= 0) {
            clearInterval(refreshTicker);
            refreshTicker = null;
            window.updateLiveChartData().then(() => {
                if (!manualCsvUrl) startRefreshCycle();
            });
        }
    }, 1000);
}

window._startRefreshCycle = startRefreshCycle;
window._stopRefreshCycle = stopRefreshCycle;
window._setRefreshInterval = function(sec) {
    refreshIntervalSeconds = Math.max(1, parseInt(sec, 10) || 5);
    if (refreshTicker) {
        startRefreshCycle();
    }
};

document.addEventListener('DOMContentLoaded', async () => {
    initializeLiveChart();

    const savedTheme = localStorage.getItem("theme") || "dark";
    applyGlobalTheme(savedTheme);

    await populateCsvSelector();
    const statusData = await checkStatus();
    await window.updateLiveChartData();

    if (statusData && statusData.monitoring) {
        startRefreshCycle();
    }

    setInterval(checkStatus, 5000);
});
