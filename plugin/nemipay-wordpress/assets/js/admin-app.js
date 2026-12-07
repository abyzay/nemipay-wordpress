(function () {
    'use strict';

    var cfg = window.nemipayAdminConfig || {};
    var root = document.getElementById('nemipay-admin-root');
    if (!root) {
        return;
    }

    var state = {
        tab: cfg.initialTab || 'overview',
        bootstrap: null,
        refreshingBootstrap: false,
        analyticsDays: 14,
        analytics: null,
        analyticsLoading: false,
        charges: {
            items: [],
            nextCursor: null,
            loading: false,
            filters: { status: '', from: '', to: '', q: '' },
        },
        selectedCharge: null,
        diagnostics: null,
        diagnosticsLoading: false,
        wizardStep: 1,
        toast: null,
        busy: false,
    };

    var toastTimer = null;

    var ICONS = {
        overview: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v18h18"/><rect x="7" y="10" width="3" height="7" rx="1"/><rect x="12" y="6" width="3" height="11" rx="1"/><rect x="17" y="13" width="3" height="4" rx="1"/></svg>',
        transactions: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3l4 4-4 4"/><path d="M3 7h18"/><path d="M7 21l-4-4 4-4"/><path d="M21 17H3"/></svg>',
        settings: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
        tools: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>',
        wizard: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>',
        calendar: '<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="3"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>',
        calendarCheck: '<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="3"/><path d="M16 2v4M8 2v4M3 10h18"/><path d="M9 16l2 2 4-4"/></svg>',
        chartBar: '<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 20V10M12 20V4M6 20v-6"/></svg>',
        wallet: '<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="3"/><path d="M16 12h6M2 10h20"/></svg>',
        trendUp: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 7 13.5 15.5 8.5 10.5 2 17"/><polyline points="16 7 22 7 22 13"/></svg>',
        bolt: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
        refresh: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>',
        check: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>',
        clock: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>',
        closeX: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
        shield: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
        bank: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18M3 10h18M5 6l7-3 7 3M4 10v11M20 10v11M8 14v3M12 14v3M16 14v3"/></svg>',
        key: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg>',
        activity: '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
    };

    function renderPromoPhoneSvg() {
        return '<svg width="124" height="92" viewBox="0 0 124 92" fill="none" aria-hidden="true">'
            + '<circle cx="62" cy="46" r="40" fill="#DFCFFF" opacity="0.55"/>'
            + '<g transform="rotate(-12 62 46)">'
            + '<rect x="38" y="8" width="48" height="76" rx="10" fill="#FFFFFF" stroke="#6500E8" stroke-width="2"/>'
            + '<rect x="54" y="12" width="16" height="3" rx="1.5" fill="#E4D4FF"/>'
            + '<rect x="46" y="21" width="32" height="32" rx="4" fill="#FAF8FF" stroke="#E4D4FF"/>'
            + '<path d="M50 25h8v8h-8v-8zm2 2v4h4v-4h-4zm12-2h8v8h-8v-8zm2 2v4h4v-4h-4zm-16 12h8v8h-8v-8zm2 2v4h4v-4h-4zm10-2h4v4h-4v-4zm6 0h4v4h-4v-4zm-6 6h4v4h-4v-4zm6 0h4v4h-4v-4zm-10-12h4v4h-4v-4z" fill="#17152F"/>'
            + '<rect x="48" y="60" width="28" height="5" rx="2.5" fill="#6500E8" opacity="0.22"/>'
            + '<rect x="52" y="69" width="20" height="4" rx="2" fill="#E4D4FF"/>'
            + '</g>'
            + '<circle cx="88" cy="64" r="11" fill="#6500E8"/>'
            + '<path d="M83.5 64l3 3 6-6" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
            + '</svg>';
    }

    function renderWizardHeroSvg() {
        return '<svg width="180" height="176" viewBox="0 0 180 176" fill="none" aria-hidden="true">'
            + '<circle cx="90" cy="88" r="72" fill="#EFE6FF" opacity="0.75"/>'
            + '<circle cx="106" cy="70" r="46" fill="#E2D0FF" opacity="0.55"/>'
            + '<g transform="rotate(8 90 88)">'
            + '<rect x="50" y="16" width="80" height="142" rx="16" fill="#FFFFFF" stroke="#4C00B8" stroke-width="3"/>'
            + '<rect x="76" y="23" width="28" height="4" rx="2" fill="#DFCFFF"/>'
            + '<rect x="61" y="38" width="58" height="58" rx="8" fill="#FAF8FF" stroke="#E4D4FF"/>'
            + '<path d="M68 45h14v14H68V45zm4 4v6h6v-6h-6zm26-4h14v14H98V45zm4 4v6h6v-6h-6zm-34 26h14v14H68V75zm4 4v6h6v-6h-6zm16-24h6v6h-6v-6zm0 10h6v6h-6v-6zm10 10h6v6h-6v-6zm10 0h6v6h-6v-6zm-10 10h6v6h-6v-6zm10 0h6v6h-6v-6zm-18-10h6v6h-6v-6z" fill="#17152F"/>'
            + '<rect x="64" y="108" width="52" height="8" rx="4" fill="#6500E8" opacity="0.16"/>'
            + '<rect x="72" y="124" width="36" height="6" rx="3" fill="#E4D4FF"/>'
            + '</g>'
            + '<circle cx="132" cy="130" r="20" fill="#6500E8"/>'
            + '<path d="M123.5 130l5.5 5.5 11.5-11.5" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
            + '</svg>';
    }

    function escHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function safeUrl(url) {
        if (!url || typeof url !== 'string') {
            return '';
        }
        var trimmed = url.trim();
        if (trimmed.startsWith('/')) {
            return trimmed;
        }
        try {
            var parsed = new URL(trimmed, window.location.origin);
            if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
                return parsed.href;
            }
        } catch (e) {
            return '';
        }
        return '';
    }

    function formatMxnFromCents(cents) {
        var amount = Number(cents || 0) / 100;
        try {
            return new Intl.NumberFormat('es-MX', { style: 'currency', currency: 'MXN' }).format(amount);
        } catch (e) {
            return '$' + amount.toFixed(2) + ' MXN';
        }
    }

    function formatDateTime(iso) {
        if (!iso) {
            return '—';
        }
        var dt = new Date(iso);
        if (isNaN(dt.getTime())) {
            return String(iso);
        }
        return dt.toLocaleString('es-MX', { dateStyle: 'short', timeStyle: 'short' });
    }

    function formatShortDayMonth(dateStr) {
        var parts = String(dateStr || '').split('-');
        if (parts.length === 3) {
            return Number(parts[2]) + '/' + Number(parts[1]);
        }
        return String(dateStr || '').slice(5);
    }

    function statusBadge(status) {
        var s = String(status || '').toUpperCase();
        var cls = 'is-neutral';
        var label = s || 'PENDIENTE';
        if (s === 'CONFIRMED' || s === 'ACTIVE' || s === 'DELIVERED') {
            cls = 'is-confirmed';
            label = s === 'CONFIRMED' ? 'Confirmado' : s;
        } else if (s === 'AWAITING_PAYMENT' || s === 'CREATING' || s === 'PENDING' || s === 'PROCESSING' || s === 'QUEUED') {
            cls = 'is-pending';
            label = s === 'AWAITING_PAYMENT' ? 'Esperando pago' : s;
        } else if (s === 'FAILED' || s === 'EXPIRED' || s === 'CANCELLED' || s === 'ERROR' || s === 'UNDER_REVIEW') {
            cls = 'is-failed';
            if (s === 'EXPIRED') label = 'Expirado';
            else if (s === 'CANCELLED') label = 'Cancelado';
            else if (s === 'UNDER_REVIEW') label = 'En revisión';
            else if (s === 'FAILED') label = 'Fallido';
        }
        return '<span class="np-badge ' + cls + '">' + escHtml(label) + '</span>';
    }

    function activityIconForStatus(status) {
        var s = String(status || '').toUpperCase();
        if (s === 'CONFIRMED' || s === 'ACTIVE' || s === 'DELIVERED') {
            return '<span class="np-activity-status-icon is-confirmed">' + ICONS.check + '</span>';
        }
        if (s === 'FAILED' || s === 'EXPIRED' || s === 'CANCELLED' || s === 'ERROR' || s === 'UNDER_REVIEW') {
            return '<span class="np-activity-status-icon is-failed">' + ICONS.closeX + '</span>';
        }
        return '<span class="np-activity-status-icon is-pending">' + ICONS.clock + '</span>';
    }

    function showToast(message, type) {
        state.toast = { message: message, type: type || 'success' };
        if (toastTimer) {
            clearTimeout(toastTimer);
        }
        toastTimer = setTimeout(function () {
            state.toast = null;
            renderToastOnly();
        }, 4200);
        renderToastOnly();
    }

    function renderToastOnly() {
        var existing = document.getElementById('np-toast-node');
        if (existing) {
            existing.remove();
        }
        if (!state.toast) {
            return;
        }
        var node = document.createElement('div');
        node.id = 'np-toast-node';
        node.className = 'np-toast ' + (state.toast.type === 'error' ? 'is-error' : 'is-success');
        node.textContent = state.toast.message;
        document.body.appendChild(node);
    }

    function apiRequest(path, options) {
        var opts = options || {};
        var headers = Object.assign(
            {
                Accept: 'application/json',
                'X-WP-Nonce': cfg.nonce || '',
            },
            opts.headers || {}
        );
        if (opts.body && typeof opts.body !== 'string') {
            headers['Content-Type'] = 'application/json';
            opts.body = JSON.stringify(opts.body);
        }
        return fetch((cfg.restBase || '') + path, {
            method: opts.method || 'GET',
            credentials: 'same-origin',
            headers: headers,
            body: opts.body,
        }).then(function (res) {
            return res.json().catch(function () {
                return {};
            }).then(function (data) {
                if (!res.ok) {
                    var msg = (data && data.error && data.error.message) || (data && data.message) || ('Error HTTP ' + res.status);
                    throw new Error(msg);
                }
                return data;
            });
        });
    }

    function copyText(text) {
        if (!text) {
            return;
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(function () {
                showToast('Copiado al portapapeles.', 'success');
            });
            return;
        }
        var el = document.createElement('textarea');
        el.value = text;
        document.body.appendChild(el);
        el.select();
        document.execCommand('copy');
        el.remove();
        showToast('Copiado al portapapeles.', 'success');
    }

    function syncWizardStepFromBootstrap(data) {
        if (data && data.settings && data.settings.onboardingStep) {
            var incomplete = (data.wizard || []).find(function (step) {
                return !step.completed;
            });
            state.wizardStep = incomplete ? incomplete.id : 6;
        }
    }

    function loadActiveTabData() {
        if (!state.bootstrap) {
            return Promise.resolve();
        }
        if (state.tab === 'overview' && state.bootstrap.connected) {
            return loadAnalytics().then(render);
        }
        if (state.tab === 'transactions' && state.bootstrap.connected) {
            return loadCharges(false).then(render);
        }
        if (state.tab === 'tools') {
            return loadDiagnostics().then(render);
        }
        return Promise.resolve();
    }

    function loadBootstrap(options) {
        var opts = options || {};
        var skipTabLoad = Boolean(opts.skipTabLoad);
        state.refreshingBootstrap = true;

        return apiRequest('/bootstrap').then(function (data) {
            state.bootstrap = data;
            state.refreshingBootstrap = false;
            syncWizardStepFromBootstrap(data);
            render();
            if (!skipTabLoad) {
                return loadActiveTabData();
            }
        }).catch(function (err) {
            state.refreshingBootstrap = false;
            if (!state.bootstrap) {
                root.innerHTML = '<div class="np-content"><div class="np-banner is-danger"><div class="np-banner-text"><strong>Error cargando NemiPay</strong><span>' + escHtml(err.message) + '</span></div></div></div>';
            } else {
                render();
                showToast(err.message, 'error');
            }
        });
    }

    function initApp() {
        if (cfg.initialBootstrap) {
            state.bootstrap = cfg.initialBootstrap;
            if (cfg.initialAnalytics) {
                state.analytics = cfg.initialAnalytics;
            }
            syncWizardStepFromBootstrap(state.bootstrap);
            state.refreshingBootstrap = Boolean(state.bootstrap.connected && !state.bootstrap.status);
            render();

            if (state.bootstrap.connected) {
                Promise.all([
                    loadBootstrap({ skipTabLoad: true }),
                    loadActiveTabData(),
                ]);
            } else if (state.tab === 'tools') {
                loadDiagnostics().then(render);
            }
            return;
        }
        loadBootstrap();
    }

    function loadAnalytics() {
        if (!state.bootstrap || !state.bootstrap.connected) {
            state.analytics = null;
            return Promise.resolve();
        }
        state.analyticsLoading = true;
        return apiRequest('/analytics?days=' + encodeURIComponent(state.analyticsDays)).then(function (data) {
            state.analytics = data;
        }).catch(function (err) {
            showToast(err.message, 'error');
        }).finally(function () {
            state.analyticsLoading = false;
        });
    }

    function loadCharges(append) {
        if (!state.bootstrap || !state.bootstrap.connected) {
            state.charges.items = [];
            state.charges.nextCursor = null;
            return Promise.resolve();
        }
        state.charges.loading = true;
        var params = new URLSearchParams();
        var f = state.charges.filters;
        if (f.status) params.set('status', f.status);
        if (f.from) params.set('from', f.from);
        if (f.to) params.set('to', f.to);
        if (f.q) params.set('q', f.q);
        params.set('limit', '25');
        if (append && state.charges.nextCursor) {
            params.set('cursor', state.charges.nextCursor);
        }
        return apiRequest('/charges?' + params.toString()).then(function (data) {
            var items = Array.isArray(data.items) ? data.items : [];
            state.charges.items = append ? state.charges.items.concat(items) : items;
            state.charges.nextCursor = data.nextCursor || null;
        }).catch(function (err) {
            showToast(err.message, 'error');
        }).finally(function () {
            state.charges.loading = false;
        });
    }

    function loadDiagnostics() {
        state.diagnosticsLoading = true;
        return apiRequest('/diagnostics').then(function (data) {
            state.diagnostics = data;
        }).catch(function (err) {
            showToast(err.message, 'error');
        }).finally(function () {
            state.diagnosticsLoading = false;
        });
    }

    function switchTab(tab) {
        state.tab = tab;
        render();
        if (tab === 'overview' && state.bootstrap && state.bootstrap.connected) {
            loadAnalytics().then(render);
            return;
        }
        if (tab === 'transactions' && state.bootstrap && state.bootstrap.connected) {
            loadCharges(false).then(render);
            return;
        }
        if (tab === 'tools') {
            loadDiagnostics().then(render);
            return;
        }
    }

    function buildSmoothPath(coords) {
        if (coords.length === 0) {
            return '';
        }
        if (coords.length === 1) {
            return 'M ' + coords[0].x + ' ' + coords[0].y;
        }
        var d = 'M ' + coords[0].x.toFixed(1) + ' ' + coords[0].y.toFixed(1);
        for (var i = 0; i < coords.length - 1; i++) {
            var p0 = coords[i === 0 ? i : i - 1];
            var p1 = coords[i];
            var p2 = coords[i + 1];
            var p3 = coords[i + 2 < coords.length ? i + 2 : i + 1];
            var cp1x = p1.x + (p2.x - p0.x) / 6;
            var cp1y = p1.y + (p2.y - p0.y) / 6;
            var cp2x = p2.x - (p3.x - p1.x) / 6;
            var cp2y = p2.y - (p3.y - p1.y) / 6;
            d += ' C ' + cp1x.toFixed(1) + ' ' + cp1y.toFixed(1)
                + ', ' + cp2x.toFixed(1) + ' ' + cp2y.toFixed(1)
                + ', ' + p2.x.toFixed(1) + ' ' + p2.y.toFixed(1);
        }
        return d;
    }

    function renderChartSvg(series) {
        var pts = Array.isArray(series) ? series : [];
        if (pts.length === 0) {
            return '<div class="np-empty">Sin movimientos en el periodo seleccionado.</div>';
        }
        var width = Math.max(540, pts.length * 42);
        var height = 225;
        var padX = 24;
        var padBottom = 34;
        var padTop = 22;
        var baseLineY = height - padBottom;
        var usableH = baseLineY - padTop;
        var maxVal = 0;
        pts.forEach(function (p) {
            var val = Number(p.confirmedCents || 0);
            if (val > maxVal) maxVal = val;
        });

        var coords = pts.map(function (p, idx) {
            var val = Number(p.confirmedCents || 0);
            var x = pts.length === 1
                ? width / 2
                : padX + (idx * (width - padX * 2)) / (pts.length - 1);
            var y = maxVal > 0
                ? baseLineY - Math.round((val / maxVal) * usableH)
                : baseLineY - 10;
            return { x: x, y: y, raw: p, val: val };
        });

        var svg = '<svg class="np-chart-svg" viewBox="0 0 ' + width + ' ' + height + '" role="img" aria-label="Gráfica de ventas confirmadas">';
        svg += '<defs>'
            + '<linearGradient id="npAreaGrad" x1="0" y1="0" x2="0" y2="1">'
            + '<stop offset="0%" stop-color="#8B2CFF" stop-opacity="0.24"/>'
            + '<stop offset="100%" stop-color="#8B2CFF" stop-opacity="0.01"/>'
            + '</linearGradient>'
            + '</defs>';

        // Subtle horizontal grid lines
        for (var g = 0; g <= 3; g++) {
            var gy = Math.round(padTop + (usableH * g) / 3);
            svg += '<line x1="' + padX + '" y1="' + gy + '" x2="' + (width - padX) + '" y2="' + gy + '" stroke="#F1ECF9" stroke-width="1" />';
        }
        svg += '<line x1="' + padX + '" y1="' + baseLineY + '" x2="' + (width - padX) + '" y2="' + baseLineY + '" stroke="#E4DDF3" stroke-width="1" />';

        // Vertical faint guide lines
        coords.forEach(function (c, idx) {
            if (pts.length <= 16 || idx % 2 === 0) {
                svg += '<line x1="' + c.x.toFixed(1) + '" y1="' + padTop + '" x2="' + c.x.toFixed(1) + '" y2="' + baseLineY + '" stroke="#F7F4FC" stroke-width="1" />';
            }
        });

        var linePath = buildSmoothPath(coords);
        if (coords.length > 1) {
            var areaPath = linePath
                + ' L ' + coords[coords.length - 1].x.toFixed(1) + ' ' + baseLineY
                + ' L ' + coords[0].x.toFixed(1) + ' ' + baseLineY + ' Z';
            svg += '<path d="' + areaPath + '" fill="url(#npAreaGrad)"/>';
            svg += '<path d="' + linePath + '" fill="none" stroke="#8B2CFF" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>';
        }

        coords.forEach(function (c, idx) {
            var isLast = idx === coords.length - 1;
            var dateLabel = formatShortDayMonth(c.raw.date);
            var tip = escHtml(c.raw.date + ': ' + formatMxnFromCents(c.val) + ' (' + (c.raw.confirmedCount || 0) + ' pagados)');
            svg += '<g>';
            svg += '<title>' + tip + '</title>';
            if (isLast) {
                svg += '<circle cx="' + c.x.toFixed(1) + '" cy="' + c.y.toFixed(1) + '" r="8" fill="#6500E8" opacity="0.16"/>';
                svg += '<circle cx="' + c.x.toFixed(1) + '" cy="' + c.y.toFixed(1) + '" r="4.8" fill="#6500E8" stroke="#FFFFFF" stroke-width="2"/>';
            } else {
                svg += '<circle cx="' + c.x.toFixed(1) + '" cy="' + c.y.toFixed(1) + '" r="3.6" fill="#A674FF" stroke="#FFFFFF" stroke-width="1.5"/>';
            }
            if (pts.length <= 16 || idx % 2 === 0 || isLast) {
                svg += '<text x="' + c.x.toFixed(1) + '" y="' + (height - 11) + '" text-anchor="middle" font-size="10.5" fill="#666082">' + escHtml(dateLabel) + '</text>';
            }
            svg += '</g>';
        });

        svg += '</svg>';
        return '<div class="np-chart-wrap">' + svg + '</div>';
    }

    function renderOverview() {
        var b = state.bootstrap;
        if (!b.connected) {
            return '<div class="np-card np-wizard-detail-card">'
                + '<div class="np-wizard-split">'
                + '<div class="np-wizard-split-main">'
                + '<h3 class="np-card-title" style="font-size:20px;">Bienvenido a NemiPay CoDi para WooCommerce</h3>'
                + '<p class="np-card-sub" style="margin-top:6px;font-size:13.5px;">Conecta tu tienda con AWS y tu API Key de Pey en minutos usando el Asistente guiado de 6 pasos.</p>'
                + '<div style="margin-top:18px;"><button type="button" class="np-btn np-btn-primary" data-go-tab="wizard">Iniciar Asistente de Configuración</button></div>'
                + '</div>'
                + '<div class="np-wizard-hero-art">' + renderWizardHeroSvg() + '</div>'
                + '</div>'
                + '</div>';
        }

        var st = b.status || {};
        var bannerHtml = '';
        if (b.status && (!st.readyForPayments || !b.woocommerce.gatewayEnabled)) {
            bannerHtml = '<div class="np-banner is-info">'
                + '<div class="np-banner-text">'
                + '<strong>Configuración pendiente para cobrar en WooCommerce</strong>'
                + '<span>' + escHtml(st.peyConnectivityMessage || 'Completa todos los pasos del Asistente y habilita la pasarela.') + '</span>'
                + '</div>'
                + '<button type="button" class="np-btn np-btn-primary np-btn-sm" data-go-tab="wizard">Completar Asistente</button>'
                + '</div>';
        }

        var a = state.analytics || {
            todayCents: 0, todayCount: 0,
            weekCents: 0, weekCount: 0,
            monthCents: 0, monthCount: 0,
            totalConfirmedCount: 0, totalPendingCount: 0, totalFailedCount: 0, totalExpiredCount: 0,
            series: [], recentCharges: [],
        };
        var confirmedCnt = Math.max(0, Number(a.totalConfirmedCount || 0));
        var pendingCnt = Math.max(0, Number(a.totalPendingCount || 0));
        var failedCnt = Math.max(0, Number(a.totalFailedCount || 0));
        var expiredCnt = Math.max(0, Number(a.totalExpiredCount || 0));
        var totalTx = confirmedCnt + pendingCnt + failedCnt + expiredCnt;

        var recentHtml = state.analyticsLoading && !state.analytics
            ? '<div style="display:grid;gap:10px;padding:8px 0;"><div class="np-skeleton-line" style="width:88%;"></div><div class="np-skeleton-line" style="width:74%;"></div><div class="np-skeleton-line" style="width:80%;"></div></div>'
            : '<div class="np-empty">Aún no hay cobros CoDi registrados.</div>';
        if (Array.isArray(a.recentCharges) && a.recentCharges.length > 0) {
            recentHtml = '<div class="np-activity-list">' + a.recentCharges.slice(0, 6).map(function (c) {
                return '<div class="np-activity-item">'
                    + '<div class="np-activity-left">'
                    + activityIconForStatus(c.status)
                    + '<div>'
                    + '<strong>Pedido #' + escHtml(c.wcOrderNumber || c.wcOrderId) + '</strong>'
                    + '<div class="np-card-sub">' + escHtml(c.customerName || 'Cliente') + ' · ' + escHtml(formatDateTime(c.createdAt)) + '</div>'
                    + '</div>'
                    + '</div>'
                    + '<div class="np-activity-right">'
                    + '<div class="np-activity-amount">' + escHtml(formatMxnFromCents(c.amountCents)) + '</div>'
                    + statusBadge(c.status)
                    + '</div>'
                    + '</div>';
            }).join('') + '</div>';
        }

        return bannerHtml
            + '<div class="np-kpi-grid">'
            + '<div class="np-card np-kpi-card"><span class="np-kpi-icon is-violet">' + ICONS.calendar + '</span><div class="np-kpi-body"><div class="np-kpi-label">Ventas del día</div><div class="np-kpi-value">' + escHtml(formatMxnFromCents(a.todayCents)) + '</div><div class="np-kpi-meta is-up">' + escHtml(a.todayCount) + ' pagos confirmados hoy</div></div></div>'
            + '<div class="np-card np-kpi-card"><span class="np-kpi-icon is-mint">' + ICONS.calendarCheck + '</span><div class="np-kpi-body"><div class="np-kpi-label">Ventas de la semana</div><div class="np-kpi-value">' + escHtml(formatMxnFromCents(a.weekCents)) + '</div><div class="np-kpi-meta is-up">' + escHtml(a.weekCount) + ' pagos últimos 7 días</div></div></div>'
            + '<div class="np-card np-kpi-card"><span class="np-kpi-icon is-amber">' + ICONS.chartBar + '</span><div class="np-kpi-body"><div class="np-kpi-label">Ventas del mes</div><div class="np-kpi-value">' + escHtml(formatMxnFromCents(a.monthCents)) + '</div><div class="np-kpi-meta is-up">' + escHtml(a.monthCount) + ' pagos últimos 30 días</div></div></div>'
            + '<div class="np-card np-kpi-card"><span class="np-kpi-icon is-mint">' + ICONS.wallet + '</span><div class="np-kpi-body"><div class="np-kpi-label">Total transacciones</div><div class="np-kpi-value">' + escHtml(totalTx) + '</div><div class="np-kpi-meta">' + escHtml(confirmedCnt) + ' confirmados · ' + escHtml(pendingCnt) + ' pendientes · ' + escHtml(failedCnt + expiredCnt) + ' fallidos/exp.</div></div></div>'
            + '</div>'
            + '<div class="np-two-col">'
            + '<div class="np-card">'
            + '<div class="np-card-header">'
            + '<div class="np-card-title-wrap"><span class="np-title-icon">' + ICONS.trendUp + '</span><div><h3 class="np-card-title">Ingresos CoDi por día</h3><p class="np-card-sub">Confirmaciones verificadas vía Standard Webhooks</p></div></div>'
            + '<div class="np-bar-group">'
            + [7, 14, 30].map(function (d) {
                return '<button type="button" class="np-btn np-btn-sm ' + (state.analyticsDays === d ? 'np-btn-primary' : 'np-btn-ghost') + '" data-days="' + d + '">' + d + 'd</button>';
            }).join('')
            + '</div>'
            + '</div>'
            + renderChartSvg(a.series)
            + '</div>'
            + '<div class="np-card">'
            + '<div class="np-card-header"><div class="np-card-title-wrap"><span class="np-title-icon">' + ICONS.bolt + '</span><div><h3 class="np-card-title">Actividad reciente</h3><p class="np-card-sub">Últimos movimientos de tu CoDi</p></div></div><button type="button" class="np-btn np-btn-secondary np-btn-sm" data-go-tab="transactions">Ver todo →</button></div>'
            + recentHtml
            + '</div>'
            + '</div>';
    }

    function renderTransactions() {
        var b = state.bootstrap;
        if (!b.connected) {
            return renderOverview();
        }
        var f = state.charges.filters;
        var rowsHtml = '';
        if (state.charges.loading && state.charges.items.length === 0) {
            rowsHtml = '<tr><td colspan="8" class="np-empty">Cargando transacciones...</td></tr>';
        } else if (state.charges.items.length === 0) {
            rowsHtml = '<tr><td colspan="8" class="np-empty">No se encontraron transacciones con esos filtros.</td></tr>';
        } else {
            rowsHtml = state.charges.items.map(function (item) {
                var editHref = safeUrl(item.orderEditUrl);
                var orderLink = editHref
                    ? '<a href="' + escHtml(editHref) + '">#' + escHtml(item.wcOrderNumber || item.wcOrderId) + '</a>'
                    : '#' + escHtml(item.wcOrderNumber || item.wcOrderId);
                return '<tr>'
                    + '<td class="np-mono">' + escHtml(item.chargeId) + '</td>'
                    + '<td><strong>' + orderLink + '</strong></td>'
                    + '<td>' + escHtml(formatDateTime(item.createdAt)) + '</td>'
                    + '<td>' + escHtml(item.customerName || 'Cliente') + '</td>'
                    + '<td><strong>' + escHtml(formatMxnFromCents(item.amountCents)) + '</strong></td>'
                    + '<td>' + statusBadge(item.status) + '</td>'
                    + '<td class="np-mono">' + escHtml(item.peyCodiQrId || '—') + '</td>'
                    + '<td><button type="button" class="np-btn np-btn-secondary np-btn-sm" data-open-charge="' + escHtml(item.chargeId) + '">Detalles</button></td>'
                    + '</tr>';
            }).join('');
        }

        return '<div class="np-card">'
            + '<div class="np-card-header"><div class="np-card-title-wrap"><span class="np-title-icon">' + ICONS.transactions + '</span><div><h3 class="np-card-title">Transacciones CoDi</h3><p class="np-card-sub">Consulta todos tus movimientos realizados con NemiPay</p></div></div>'
            + '<button type="button" class="np-btn np-btn-secondary np-btn-sm" id="np-refresh-charges">' + ICONS.refresh + '<span>Actualizar</span></button></div>'
            + '<form class="np-filters" id="np-charges-filter-form">'
            + '<input type="search" class="np-input np-filter-search" id="np-filter-q" placeholder="Pedido, QR ID o referencia..." value="' + escHtml(f.q) + '">'
            + '<select class="np-select" id="np-filter-status">'
            + '<option value="">Todos los estados</option>'
            + ['CONFIRMED', 'AWAITING_PAYMENT', 'EXPIRED', 'CANCELLED', 'FAILED', 'UNDER_REVIEW'].map(function (st) {
                return '<option value="' + st + '"' + (f.status === st ? ' selected' : '') + '>' + st + '</option>';
            }).join('')
            + '</select>'
            + '<input type="date" class="np-input" id="np-filter-from" value="' + escHtml(f.from) + '">'
            + '<input type="date" class="np-input" id="np-filter-to" value="' + escHtml(f.to) + '">'
            + '<button type="submit" class="np-btn np-btn-primary np-btn-sm">Filtrar</button>'
            + '<button type="button" class="np-btn np-btn-ghost np-btn-sm" id="np-clear-filters">Limpiar</button>'
            + '</form>'
            + '<div class="np-table-wrap"><table class="np-table">'
            + '<thead><tr><th>ID Cobro</th><th>Pedido WC</th><th>Fecha</th><th>Cliente</th><th>Importe</th><th>Estado</th><th>Identificador Pey</th><th>Acción</th></tr></thead>'
            + '<tbody>' + rowsHtml + '</tbody>'
            + '</table></div>'
            + (state.charges.nextCursor ? '<div style="margin-top:16px;text-align:center;"><button type="button" class="np-btn np-btn-secondary" id="np-load-more-charges">Cargar más</button></div>' : '')
            + '</div>';
    }

    function renderSettings() {
        var b = state.bootstrap;
        var st = b.status || {};
        var wc = b.woocommerce || {};
        var ba = st.bankAccount || null;

        return '<div class="np-settings-grid">'
            + '<div class="np-card">'
            + '<div class="np-card-header"><div class="np-card-title-wrap"><span class="np-title-icon">' + ICONS.bank + '</span><div><h3 class="np-card-title">Cuenta Bancaria CoDi y Pasarela WooCommerce</h3><p class="np-card-sub">Estado real devuelto por Pey sin asumir activación</p></div></div></div>'
            + '<div style="padding:14px;border-radius:12px;background:#FAF8FF;border:1px solid #EAE4F6;margin-bottom:16px;">'
            + (ba
                ? '<strong>' + escHtml(ba.alias || ba.legalName) + '</strong> · CLABE ••••' + escHtml(ba.clabeLast4) + ' ' + statusBadge(ba.codiStatus)
                + (ba.errorMessage ? '<div class="np-help" style="color:#DC2626;">' + escHtml(ba.errorMessage) + '</div>' : '')
                : '<span class="np-card-sub">No hay una cuenta CLABE registrada vía <code>POST /bank-account</code>. Se usará la cuenta vinculada a tu API Key en portal.pey.mx.</span>')
            + (b.connected ? '<div style="margin-top:10px;"><button type="button" class="np-btn np-btn-secondary np-btn-sm" id="np-sync-bank-btn">Consultar estado real en Pey</button></div>' : '')
            + '</div>'
            + '<form id="np-settings-bank-form">'
            + '<div class="np-field"><label>CLABE interbancaria (18 dígitos)</label><input type="text" maxlength="18" class="np-input" id="np-ba-clabe" placeholder="012180015826225713"></div>'
            + '<div class="np-field"><label>Titular o Razón Social</label><input type="text" class="np-input" id="np-ba-legal" placeholder="Nombre legal exacto"></div>'
            + '<div class="np-field"><label>Tipo de persona</label><select class="np-select" id="np-ba-entity"><option value="PERSON">Persona Física (PERSON)</option><option value="BUSINESS">Persona Moral (BUSINESS)</option></select></div>'
            + '<div class="np-field"><label>RFC (opcional)</label><input type="text" class="np-input" id="np-ba-taxid" placeholder="XAXX010101000"></div>'
            + '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px;">'
            + '<button type="submit" class="np-btn np-btn-secondary"' + (b.connected ? '' : ' disabled') + '>Registrar CLABE en Pey</button>'
            + (cfg.testClabe ? '<button type="button" class="np-btn np-btn-ghost np-btn-sm" id="np-fill-test-clabe">Usar CLABE de prueba oficial Pey</button>' : '')
            + '</div></form>'
            + '<hr style="border:none;border-top:1px solid #EFEAF8;margin:16px 0;">'
            + '<form id="np-settings-gateway-form">'
            + '<h4 style="margin:0 0 10px;font-size:14.5px;color:var(--np-ink);">Opciones de Checkout WooCommerce</h4>'
            + '<label class="np-checkbox-row"><input type="checkbox" id="np-gw-enabled"' + (wc.gatewayEnabled ? ' checked' : '') + '><span>Habilitar NemiPay CoDi (QR) en el checkout</span></label>'
            + '<div class="np-field"><label>Título visible al comprador</label><input type="text" class="np-input" id="np-gw-title" value="' + escHtml(wc.gatewayTitle) + '"></div>'
            + '<div class="np-field"><label>Descripción</label><textarea rows="2" class="np-textarea" id="np-gw-desc">' + escHtml(wc.gatewayDescription) + '</textarea></div>'
            + '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">'
            + '<button type="submit" class="np-btn np-btn-primary">Guardar método WooCommerce</button>'
            + '<a class="np-btn np-btn-ghost np-btn-sm" href="' + escHtml(safeUrl(wc.wcSettingsUrl) || '#') + '">Abrir en WooCommerce</a>'
            + '</div></form></div>'

            + '<div class="np-card">'
            + '<div class="np-card-header"><div class="np-card-title-wrap"><span class="np-title-icon">' + ICONS.key + '</span><div><h3 class="np-card-title">Rotación segura de credenciales WP &lt;-&gt; AWS</h3><p class="np-card-sub">Soporta ventana de gracia dual para callbacks en tránsito sin tiempo muerto.</p></div></div></div>'
            + '<form id="np-rotate-form">'
            + '<label class="np-checkbox-row"><input type="checkbox" id="np-rot-client" checked><span>Rotar secreto HMAC WordPress -&gt; AWS (<code>client_secret</code>)</span></label>'
            + '<label class="np-checkbox-row"><input type="checkbox" id="np-rot-callback" checked><span>Rotar secreto HMAC AWS -&gt; WordPress (<code>callback_secret</code>)</span></label>'
            + '<label class="np-checkbox-row"><input type="checkbox" id="np-rot-webhook"><span>Rotar URL única del webhook de Pey (requiere actualizar portal.pey.mx)</span></label>'
            + '<div class="np-field"><label>Horas de gracia para secreto anterior</label><input type="number" min="1" max="168" class="np-input" id="np-rot-grace" value="24"></div>'
            + '<button type="submit" class="np-btn np-btn-danger"' + (b.connected ? '' : ' disabled') + '>Ejecutar rotación de llaves</button>'
            + '</form></div>'
            + '</div>';
    }

    function renderTools() {
        var d = state.diagnostics;
        if (!d) {
            return '<div class="np-card"><div class="np-empty">Cargando diagnóstico...</div></div>';
        }
        var checksRows = (d.checks || []).map(function (c) {
            return '<tr>'
                + '<td><strong>' + escHtml(c.label) + '</strong><div class="np-card-sub">' + escHtml(c.detail) + '</div></td>'
                + '<td>' + escHtml(c.value) + '</td>'
                + '<td><span class="np-badge ' + (c.ok ? 'is-confirmed' : 'is-pending') + '">' + (c.ok ? 'OK' : 'Revisar') + '</span></td>'
                + '</tr>';
        }).join('');

        return '<div class="np-card">'
            + '<div class="np-card-header"><div class="np-card-title-wrap"><span class="np-title-icon">' + ICONS.activity + '</span><div><h3 class="np-card-title">Diagnóstico del Plugin y Conexión Pey</h3><p class="np-card-sub">Verificación en tiempo real sin exponer secretos</p></div></div>'
            + '<div style="display:flex;gap:8px;flex-wrap:wrap;">'
            + '<button type="button" class="np-btn np-btn-primary np-btn-sm" id="np-tool-test-conn">Probar conexión Pey</button>'
            + '</div></div>'
            + '<div class="np-table-wrap"><table class="np-table"><thead><tr><th>Verificación</th><th>Valor</th><th>Estado</th></tr></thead><tbody>' + checksRows + '</tbody></table></div>'
            + '</div>';
    }

    function renderWizardStepBody(stepId) {
        var b = state.bootstrap;
        var s = b.settings || {};
        var st = b.status || {};
        var wc = b.woocommerce || {};

        if (stepId === 1) {
            return '<h3 class="np-card-title" style="font-size:19px;">Paso 1 · Bienvenida a NemiPay CoDi</h3>'
                + '<p class="np-card-sub" style="margin-top:4px;">Recibe pagos CoDi sin comisiones en tu tienda WooCommerce usando la API oficial de Pey.</p>'
                + '<div class="np-detail-grid">'
                + '<div class="np-detail-cell"><small>Tienda detectada</small><strong>' + escHtml(wc.storeName || 'WordPress') + '</strong></div>'
                + '<div class="np-detail-cell"><small>Moneda WooCommerce</small><strong>' + escHtml(wc.currency || 'N/A') + ' ' + (wc.currency === 'MXN' ? '✓' : '(Cambia a MXN)') + '</strong></div>'
                + '<div class="np-detail-cell"><small>HPOS</small><strong>' + (wc.hposEnabled ? 'Activo y compatible' : 'Legacy CPT (compatible)') + '</strong></div>'
                + '<div class="np-detail-cell"><small>HTTPS</small><strong>' + (wc.isHttps ? 'HTTPS Activo' : 'HTTP Local') + '</strong></div>'
                + '</div>'
                + '<button type="button" class="np-btn np-btn-primary" data-wizard-next="2">Continuar al Paso 2</button>';
        }

        if (stepId === 2) {
            return '<h3 class="np-card-title" style="font-size:19px;">Paso 2 · Conectar cuenta de tienda</h3>'
                + '<p class="np-card-sub" style="margin-top:4px;">Registra un identificador único y llaves HMAC para tu tienda.</p>'
                + '<div style="margin-top:16px;">'
                + (b.connected
                    ? '<div class="np-banner is-success"><div class="np-banner-text"><strong>Tienda conectada correctamente</strong><span>Tenant ID: ' + escHtml(s.tenantId) + '</span></div><button type="button" class="np-btn np-btn-primary np-btn-sm" data-wizard-next="3">Continuar al Paso 3</button></div>'
                    : '<form id="np-wiz-connect-form"><div class="np-field"><label>URL Backend AWS NemiPay</label><input type="url" class="np-input" id="np-wiz-api-url" value="' + escHtml(s.apiBaseUrl) + '" required></div><div class="np-field"><label>Nombre comercial de tu tienda</label><input type="text" class="np-input" id="np-wiz-store-name" value="' + escHtml(wc.storeName) + '" required></div><button type="submit" class="np-btn np-btn-primary">Conectar tienda en AWS</button></form>')
                + '</div>';
        }

        if (stepId === 3) {
            return '<h3 class="np-card-title" style="font-size:19px;">Paso 3 · Credenciales Pey (API Key segura)</h3>'
                + '<p class="np-card-sub" style="margin-top:4px;margin-bottom:16px;">Genera tu API Key en <code>portal.pey.mx</code>.</p>'
                + (!b.connected ? '<div class="np-banner is-danger"><div class="np-banner-text"><strong>Paso 2 requerido</strong><span>Conecta tu tienda en el Paso 2 primero.</span></div></div>' : '')
                + '<form id="np-wiz-key-form">'
                + '<div class="np-field"><label>API Key de Pey (' + (st.peyApiKeyConfigured ? 'Ya configurada — ingresa solo si deseas actualizar' : 'Requerida') + ')</label><input type="password" class="np-input" id="np-wiz-pey-key" autocomplete="new-password" placeholder="Pega tu API Key de Pey" ' + (!b.connected ? 'disabled' : '') + '></div>'
                + '<div class="np-field"><label>Modo de cuenta bancaria CoDi</label><select class="np-select" id="np-wiz-ba-mode">'
                + '<option value="API_KEY_DEFAULT"' + (s.bankAccountMode === 'API_KEY_DEFAULT' ? ' selected' : '') + '>Usar cuenta vinculada a esta API Key en portal.pey.mx</option>'
                + '<option value="REGISTERED_BANK_ACCOUNT"' + (s.bankAccountMode === 'REGISTERED_BANK_ACCOUNT' ? ' selected' : '') + '>Registrar CLABE dedicada vía API de Pey</option>'
                + '</select></div>'
                + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
                + '<button type="submit" class="np-btn np-btn-primary"' + (!b.connected ? ' disabled' : '') + '>Guardar API Key</button>'
                + (st.peyApiKeyConfigured ? '<button type="button" class="np-btn np-btn-secondary" data-wizard-next="4">Ir al Paso 4</button>' : '')
                + '</div></form>';
        }

        if (stepId === 4) {
            return '<h3 class="np-card-title" style="font-size:19px;">Paso 4 · Registrar integración de Webhooks (Standard Webhooks)</h3>'
                + '<p class="np-card-sub" style="margin-top:4px;margin-bottom:16px;">En <code>portal.pey.mx → Desarrollador → Webhooks</code>, pega exactamente esta URL y copia tu secreto <code>whsec_...</code> abajo.</p>'
                + '<div class="np-field"><label>Tu URL de Webhook exclusiva (no compartir)</label><div class="np-copy-box"><div class="np-code-box">' + escHtml(s.webhookUrl || 'Conecta el Paso 2 primero') + '</div><button type="button" class="np-btn np-btn-secondary np-btn-sm" data-copy="' + escHtml(s.webhookUrl) + '">Copiar URL</button></div></div>'
                + '<form id="np-wiz-whsec-form">'
                + '<div class="np-field"><label>Webhook Secret de Pey (' + (st.peyWebhookSecretConfigured ? 'Configurado — ingresa para actualizar' : 'Requerido') + ')</label><input type="password" class="np-input" id="np-wiz-whsec" autocomplete="new-password" placeholder="whsec_..." ' + (!b.connected ? 'disabled' : '') + '></div>'
                + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
                + '<button type="submit" class="np-btn np-btn-primary"' + (!b.connected ? ' disabled' : '') + '>Guardar Webhook Secret</button>'
                + (st.peyWebhookSecretConfigured ? '<button type="button" class="np-btn np-btn-secondary" data-wizard-next="5">Ir al Paso 5</button>' : '')
                + '</div></form>';
        }

        if (stepId === 5) {
            return '<h3 class="np-card-title" style="font-size:19px;">Paso 5 · Verificar conexión real con Pey</h3>'
                + '<p class="np-card-sub" style="margin-top:4px;">Verificamos automáticamente la información de tu cuenta con Pey para confirmar que esté lista para operar.</p>'
                + '<div style="padding:14px;border-radius:12px;background:#FAF8FF;border:1px solid #EAE4F6;margin:16px 0;">'
                + '<div><strong>Conectividad API Pey:</strong> ' + (st.peyConnectivityOk ? statusBadge('ACTIVE') : statusBadge('PENDING')) + '</div>'
                + '<div class="np-help" style="margin-top:6px;">' + escHtml(st.peyConnectivityMessage || 'Haz clic en "Probar conexión real" para verificar tus credenciales.') + '</div>'
                + '</div>'
                + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
                + '<button type="button" class="np-btn np-btn-primary" id="np-wiz-test-btn"' + (!b.connected ? ' disabled' : '') + '>Probar conexión real con Pey</button>'
                + (st.readyForPayments ? '<button type="button" class="np-btn np-btn-secondary" data-wizard-next="6">Ir al Paso 6</button>' : '')
                + '</div>';
        }

        return '<div class="np-wizard-split">'
            + '<div class="np-wizard-split-main">'
            + '<h3 class="np-card-title" style="font-size:19px;">Paso 6 · Activar NemiPay CoDi en WooCommerce</h3>'
            + '<p class="np-card-sub" style="margin-top:6px;">Habilita la pasarela en WooCommerce para que tus clientes puedan pagar pedidos completos en MXN escaneando códigos QR CoDi.</p>'
            + '<div style="margin:18px 0;">Estado actual de la pasarela: ' + (wc.gatewayEnabled ? statusBadge('ACTIVE') : statusBadge('PENDING')) + '</div>'
            + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
            + '<button type="button" class="np-btn np-btn-primary" id="np-wiz-enable-btn">' + (wc.gatewayEnabled ? 'Pasarela Activa (Reconfirmar)' : 'Activar NemiPay en WooCommerce') + '</button>'
            + '<button type="button" class="np-btn np-btn-secondary" data-go-tab="overview">Ir al Panel Resumen</button>'
            + '</div>'
            + '</div>'
            + '<div class="np-wizard-hero-art">' + renderWizardHeroSvg() + '</div>'
            + '</div>';
    }

    function renderWizard() {
        var steps = (state.bootstrap && state.bootstrap.wizard) || [];
        var doneCount = steps.filter(function (x) {
            return x.completed;
        }).length;
        var pct = Math.round((doneCount / 6) * 100);

        var stepperHtml = steps.map(function (st) {
            var cls = 'np-step-item' + (st.completed ? ' is-done' : '') + (state.wizardStep === st.id ? ' is-current' : '');
            return '<button type="button" class="' + cls + '" data-wizard-step="' + st.id + '">'
                + '<span class="np-step-num">' + (st.completed ? '✓' : escHtml(st.id)) + '</span>'
                + '<span class="np-step-meta"><strong>' + escHtml(st.title) + '</strong><span>' + escHtml(st.detail) + '</span></span>'
                + '</button>';
        }).join('');

        return '<div class="np-banner is-info">'
            + '<div class="np-banner-text"><strong>Progreso de instalación NemiPay</strong><span>' + doneCount + ' de 6 pasos completados</span></div>'
            + '<div class="np-wizard-progress-bar" aria-label="Progreso del asistente"><div class="np-wizard-progress-fill" style="width:' + pct + '%;"></div></div>'
            + '</div>'
            + '<div class="np-wizard-layout">'
            + '<div class="np-stepper">' + stepperHtml + '</div>'
            + '<div class="np-card np-wizard-detail-card">' + renderWizardStepBody(state.wizardStep) + '</div>'
            + '</div>';
    }

    function renderChargeModal() {
        var c = state.selectedCharge;
        if (!c) {
            return '';
        }
        return '<div class="np-modal-backdrop" id="np-modal-close-bg">'
            + '<div class="np-modal" role="dialog" aria-modal="true">'
            + '<div class="np-card-header"><div><h3 class="np-card-title">Detalle de cobro ' + escHtml(c.chargeId) + '</h3><p class="np-card-sub">Pedido #' + escHtml(c.wcOrderNumber || c.wcOrderId) + ' · ' + escHtml(c.customerName || '') + '</p></div>'
            + '<button type="button" class="np-btn np-btn-ghost np-btn-sm" id="np-modal-close-btn">Cerrar</button></div>'
            + '<div style="margin-bottom:12px;">' + statusBadge(c.status) + '</div>'
            + '<div class="np-detail-grid">'
            + '<div class="np-detail-cell"><small>Importe</small><strong>' + escHtml(formatMxnFromCents(c.amountCents)) + ' MXN</strong></div>'
            + '<div class="np-detail-cell"><small>Referencia numérica</small><strong class="np-mono">' + escHtml(c.numRef) + '</strong></div>'
            + '<div class="np-detail-cell"><small>QR CoDi (Pey IDC)</small><strong class="np-mono">' + escHtml(c.peyCodiQrId || '—') + '</strong></div>'
            + '<div class="np-detail-cell"><small>Transacción Pey</small><strong class="np-mono">' + escHtml(c.peyTransactionId || '—') + '</strong></div>'
            + '<div class="np-detail-cell"><small>Clave rastreo Banxico</small><strong class="np-mono">' + escHtml(c.peyTrackingKey || '—') + '</strong></div>'
            + '<div class="np-detail-cell"><small>Callback WordPress</small><strong>' + escHtml(c.wpCallbackStatus || 'NOT_QUEUED') + '</strong></div>'
            + '<div class="np-detail-cell"><small>Creado</small><strong>' + escHtml(formatDateTime(c.createdAt)) + '</strong></div>'
            + '<div class="np-detail-cell"><small>Pagado</small><strong>' + escHtml(formatDateTime(c.paidAt)) + '</strong></div>'
            + '</div>'
            + (c.failureReason ? '<div class="np-banner is-danger"><div class="np-banner-text"><strong>Motivo</strong><span>' + escHtml(c.failureReason) + '</span></div></div>' : '')
            + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
            + '<button type="button" class="np-btn np-btn-primary np-btn-sm" id="np-modal-sync-btn" data-charge-id="' + escHtml(c.chargeId) + '">Sincronizar con Pey</button>'
            + (c.status === 'AWAITING_PAYMENT' ? '<button type="button" class="np-btn np-btn-danger np-btn-sm" id="np-modal-cancel-btn" data-charge-id="' + escHtml(c.chargeId) + '">Cancelar cobro</button>' : '')
            + (safeUrl(c.orderEditUrl) ? '<a class="np-btn np-btn-ghost np-btn-sm" href="' + escHtml(safeUrl(c.orderEditUrl)) + '">Abrir pedido WooCommerce</a>' : '')
            + '</div></div></div>';
    }

    function render() {
        if (!state.bootstrap) {
            return;
        }
        var b = state.bootstrap;
        var st = b.status || {};
        var pillDotClass = !b.connected
            ? 'is-err'
            : (!b.status && state.refreshingBootstrap
                ? 'is-syncing'
                : (st.readyForPayments && b.woocommerce.gatewayEnabled ? '' : 'is-warn'));
        var pillLabel = !b.connected
            ? 'Sin conectar a AWS'
            : (!b.status && state.refreshingBootstrap
                ? 'Sincronizando con AWS...'
                : (st.readyForPayments && b.woocommerce.gatewayEnabled ? 'CoDi Activo y Listo' : 'Configuración incompleta'));

        var navItems = [
            { id: 'overview', label: 'Resumen', icon: ICONS.overview },
            { id: 'transactions', label: 'Transacciones', icon: ICONS.transactions },
            { id: 'settings', label: 'Configuración', icon: ICONS.settings },
            { id: 'tools', label: 'Herramientas', icon: ICONS.tools },
            { id: 'wizard', label: 'Asistente', icon: ICONS.wizard, tag: '6 pasos' },
        ];

        var bodyHtml = '';
        if (state.tab === 'overview') bodyHtml = renderOverview();
        else if (state.tab === 'transactions') bodyHtml = renderTransactions();
        else if (state.tab === 'settings') bodyHtml = renderSettings();
        else if (state.tab === 'tools') bodyHtml = renderTools();
        else bodyHtml = renderWizard();

        var navHtml = navItems.map(function (item) {
            var activeCls = state.tab === item.id ? ' is-active' : '';
            var tagHtml = item.tag ? '<span class="np-nav-tag">' + escHtml(item.tag) + '</span>' : '';
            return '<button type="button" class="np-nav-btn' + activeCls + '" data-go-tab="' + escHtml(item.id) + '">'
                + '<span class="np-nav-icon">' + item.icon + '</span>'
                + '<span class="np-nav-label">' + escHtml(item.label) + '</span>'
                + tagHtml
                + '</button>';
        }).join('');

        root.innerHTML = ''
            + '<div class="np-layout">'
            + '<aside class="np-sidebar">'
            + '<div class="np-sidebar-brand">'
            + '<img class="np-sidebar-logo" src="' + escHtml(cfg.logoUrl) + '" alt="NemiPay">'
            + '<span class="np-sidebar-brand-name">NemiPay</span>'
            + '</div>'
            + '<nav class="np-nav" aria-label="Menú NemiPay">' + navHtml + '</nav>'
            + '<div class="np-sidebar-spacer"></div>'
            + '<div class="np-sidebar-promo">'
            + '<div class="np-sidebar-promo-art">' + renderPromoPhoneSvg() + '</div>'
            + '<p class="np-sidebar-promo-title">Pagos más fáciles<span>para tu negocio</span></p>'
            + '<button type="button" class="np-sidebar-promo-link" data-go-tab="wizard">Conoce más →</button>'
            + '</div>'
            + '</aside>'
            + '<div class="np-main">'
            + '<header class="np-topbar">'
            + '<div class="np-topbar-text">'
            + '<h1 class="np-brand-title">NemiPay CoDi</h1>'
            + '<p class="np-brand-sub">Pagos instantáneos vía CoDi, con el respaldo de NemiPay</p>'
            + '</div>'
            + '<div class="np-topbar-actions">'
            + '<span class="np-pill"><span class="np-pill-dot ' + pillDotClass + '"></span>' + escHtml(pillLabel) + '</span>'
            + '<button type="button" class="np-topbar-cta" data-go-tab="wizard">' + ICONS.wizard + '<span>Asistente</span></button>'
            + '</div>'
            + '</header>'
            + '<div class="np-content">' + bodyHtml + '</div>'
            + '</div>'
            + '</div>'
            + renderChargeModal();

        bindEvents();
        renderToastOnly();
    }

    function bindEvents() {
        root.querySelectorAll('[data-go-tab]').forEach(function (el) {
            el.addEventListener('click', function () {
                switchTab(el.getAttribute('data-go-tab'));
            });
        });

        root.querySelectorAll('[data-copy]').forEach(function (el) {
            el.addEventListener('click', function () {
                copyText(el.getAttribute('data-copy'));
            });
        });

        root.querySelectorAll('[data-days]').forEach(function (el) {
            el.addEventListener('click', function () {
                state.analyticsDays = Number(el.getAttribute('data-days')) || 14;
                loadAnalytics().then(render);
            });
        });

        root.querySelectorAll('[data-wizard-step]').forEach(function (el) {
            el.addEventListener('click', function () {
                state.wizardStep = Number(el.getAttribute('data-wizard-step')) || 1;
                render();
            });
        });

        root.querySelectorAll('[data-wizard-next]').forEach(function (el) {
            el.addEventListener('click', function () {
                state.wizardStep = Number(el.getAttribute('data-wizard-next')) || 1;
                render();
            });
        });

        var filterForm = document.getElementById('np-charges-filter-form');
        if (filterForm) {
            filterForm.addEventListener('submit', function (e) {
                e.preventDefault();
                state.charges.filters = {
                    q: document.getElementById('np-filter-q').value.trim(),
                    status: document.getElementById('np-filter-status').value,
                    from: document.getElementById('np-filter-from').value,
                    to: document.getElementById('np-filter-to').value,
                };
                loadCharges(false).then(render);
            });
        }

        var clearFiltersBtn = document.getElementById('np-clear-filters');
        if (clearFiltersBtn) {
            clearFiltersBtn.addEventListener('click', function () {
                state.charges.filters = { status: '', from: '', to: '', q: '' };
                loadCharges(false).then(render);
            });
        }

        var refreshChargesBtn = document.getElementById('np-refresh-charges');
        if (refreshChargesBtn) {
            refreshChargesBtn.addEventListener('click', function () {
                loadCharges(false).then(render);
            });
        }

        var loadMoreBtn = document.getElementById('np-load-more-charges');
        if (loadMoreBtn) {
            loadMoreBtn.addEventListener('click', function () {
                loadCharges(true).then(render);
            });
        }

        root.querySelectorAll('[data-open-charge]').forEach(function (el) {
            el.addEventListener('click', function () {
                var cid = el.getAttribute('data-open-charge');
                apiRequest('/charges/' + encodeURIComponent(cid)).then(function (data) {
                    state.selectedCharge = data;
                    render();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        });

        var closeBtn = document.getElementById('np-modal-close-btn');
        if (closeBtn) {
            closeBtn.addEventListener('click', function () {
                state.selectedCharge = null;
                render();
            });
        }
        var modalBg = document.getElementById('np-modal-close-bg');
        if (modalBg) {
            modalBg.addEventListener('click', function (e) {
                if (e.target === modalBg) {
                    state.selectedCharge = null;
                    render();
                }
            });
        }

        var syncChargeBtn = document.getElementById('np-modal-sync-btn');
        if (syncChargeBtn) {
            syncChargeBtn.addEventListener('click', function () {
                var cid = syncChargeBtn.getAttribute('data-charge-id');
                syncChargeBtn.disabled = true;
                apiRequest('/charges/' + encodeURIComponent(cid) + '?sync=1').then(function (data) {
                    state.selectedCharge = data;
                    showToast('Estado sincronizado con Pey.', 'success');
                    return loadCharges(false);
                }).then(render).catch(function (err) {
                    showToast(err.message, 'error');
                    syncChargeBtn.disabled = false;
                });
            });
        }

        var cancelChargeBtn = document.getElementById('np-modal-cancel-btn');
        if (cancelChargeBtn) {
            cancelChargeBtn.addEventListener('click', function () {
                var cid = cancelChargeBtn.getAttribute('data-charge-id');
                cancelChargeBtn.disabled = true;
                apiRequest('/charges/' + encodeURIComponent(cid) + '/cancel', { method: 'POST', body: {} }).then(function (data) {
                    state.selectedCharge = data;
                    showToast('Cobro cancelado.', 'success');
                    return loadCharges(false);
                }).then(render).catch(function (err) {
                    showToast(err.message, 'error');
                    cancelChargeBtn.disabled = false;
                });
            });
        }

        var wizConnectForm = document.getElementById('np-wiz-connect-form');
        if (wizConnectForm) {
            wizConnectForm.addEventListener('submit', function (e) {
                e.preventDefault();
                apiRequest('/connect', {
                    method: 'POST',
                    body: {
                        apiBaseUrl: document.getElementById('np-wiz-api-url').value.trim(),
                        storeName: document.getElementById('np-wiz-store-name').value.trim(),
                    },
                }).then(function () {
                    showToast('Tienda conectada en AWS con credenciales HMAC únicas.', 'success');
                    state.wizardStep = 3;
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var wizKeyForm = document.getElementById('np-wiz-key-form');
        if (wizKeyForm) {
            wizKeyForm.addEventListener('submit', function (e) {
                e.preventDefault();
                apiRequest('/pey-config', {
                    method: 'PUT',
                    body: {
                        peyApiKey: document.getElementById('np-wiz-pey-key').value.trim(),
                        bankAccountMode: document.getElementById('np-wiz-ba-mode').value,
                    },
                }).then(function () {
                    showToast('API Key guardada en AWS Secrets Manager.', 'success');
                    state.wizardStep = 4;
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var wizWhsecForm = document.getElementById('np-wiz-whsec-form');
        if (wizWhsecForm) {
            wizWhsecForm.addEventListener('submit', function (e) {
                e.preventDefault();
                apiRequest('/pey-config', {
                    method: 'PUT',
                    body: {
                        peyWebhookSecret: document.getElementById('np-wiz-whsec').value.trim(),
                    },
                }).then(function () {
                    showToast('Webhook Secret guardado correctamente.', 'success');
                    state.wizardStep = 5;
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var wizTestBtn = document.getElementById('np-wiz-test-btn');
        if (wizTestBtn) {
            wizTestBtn.addEventListener('click', function () {
                wizTestBtn.disabled = true;
                apiRequest('/test-connection', { method: 'POST', body: {} }).then(function (data) {
                    if (data.status && data.status.peyConnectivityOk) {
                        showToast('Conexión con Pey verificada correctamente.', 'success');
                        state.wizardStep = 6;
                    } else {
                        showToast((data.status && data.status.peyConnectivityMessage) || 'Verifica tu API Key en Pey.', 'error');
                    }
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                    wizTestBtn.disabled = false;
                });
            });
        }

        var wizEnableBtn = document.getElementById('np-wiz-enable-btn');
        if (wizEnableBtn) {
            wizEnableBtn.addEventListener('click', function () {
                apiRequest('/gateway', { method: 'POST', body: { enabled: true } }).then(function () {
                    showToast('¡NemiPay CoDi habilitado en WooCommerce!', 'success');
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var fillClabeBtn = document.getElementById('np-fill-test-clabe');
        if (fillClabeBtn) {
            fillClabeBtn.addEventListener('click', function () {
                document.getElementById('np-ba-clabe').value = cfg.testClabe || '012180015826225713';
                document.getElementById('np-ba-legal').value = cfg.testLegalName || 'Ramón Orraca Lascurain';
                document.getElementById('np-ba-entity').value = 'PERSON';
            });
        }

        var syncBankBtn = document.getElementById('np-sync-bank-btn');
        if (syncBankBtn) {
            syncBankBtn.addEventListener('click', function () {
                apiRequest('/bank-account?sync=1').then(function () {
                    showToast('Estado bancario actualizado desde Pey.', 'success');
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var bankForm = document.getElementById('np-settings-bank-form');
        if (bankForm) {
            bankForm.addEventListener('submit', function (e) {
                e.preventDefault();
                apiRequest('/bank-account', {
                    method: 'POST',
                    body: {
                        clabe: document.getElementById('np-ba-clabe').value.trim(),
                        legalName: document.getElementById('np-ba-legal').value.trim(),
                        entityType: document.getElementById('np-ba-entity').value,
                        taxId: document.getElementById('np-ba-taxid').value.trim(),
                    },
                }).then(function () {
                    showToast('Cuenta CLABE enviada a Pey para validación CoDi.', 'success');
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var gwForm = document.getElementById('np-settings-gateway-form');
        if (gwForm) {
            gwForm.addEventListener('submit', function (e) {
                e.preventDefault();
                apiRequest('/gateway', {
                    method: 'POST',
                    body: {
                        enabled: document.getElementById('np-gw-enabled').checked,
                        title: document.getElementById('np-gw-title').value.trim(),
                        description: document.getElementById('np-gw-desc').value.trim(),
                    },
                }).then(function () {
                    showToast('Pasarela WooCommerce actualizada.', 'success');
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var rotForm = document.getElementById('np-rotate-form');
        if (rotForm) {
            rotForm.addEventListener('submit', function (e) {
                e.preventDefault();
                apiRequest('/credentials/rotate', {
                    method: 'POST',
                    body: {
                        rotateClientSecret: document.getElementById('np-rot-client').checked,
                        rotateCallbackSecret: document.getElementById('np-rot-callback').checked,
                        rotateWebhookToken: document.getElementById('np-rot-webhook').checked,
                        gracePeriodHours: Number(document.getElementById('np-rot-grace').value || 24),
                    },
                }).then(function () {
                    showToast('Credenciales rotadas y sincronizadas.', 'success');
                    return loadBootstrap();
                }).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var toolTestBtn = document.getElementById('np-tool-test-conn');
        if (toolTestBtn) {
            toolTestBtn.addEventListener('click', function () {
                toolTestBtn.disabled = true;
                apiRequest('/test-connection', { method: 'POST', body: {} }).then(function (data) {
                    showToast((data.status && data.status.peyConnectivityMessage) || 'Prueba ejecutada.', data.status && data.status.peyConnectivityOk ? 'success' : 'error');
                    if (state.bootstrap && data.status) {
                        state.bootstrap.status = data.status;
                    }
                    return loadDiagnostics();
                }).then(render).catch(function (err) {
                    showToast(err.message, 'error');
                }).finally(function () {
                    toolTestBtn.disabled = false;
                });
            });
        }
    }

    initApp();
})();
