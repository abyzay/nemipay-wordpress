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
        analyticsDays: 14,
        analytics: null,
        charges: {
            items: [],
            nextCursor: null,
            loading: false,
            filters: { status: '', from: '', to: '', q: '' },
        },
        selectedCharge: null,
        diagnostics: null,
        wizardStep: 1,
        toast: null,
        busy: false,
    };

    var toastTimer = null;

    function escHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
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
            return escHtml(iso);
        }
        return dt.toLocaleString('es-MX', { dateStyle: 'short', timeStyle: 'short' });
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

    function loadBootstrap() {
        return apiRequest('/bootstrap').then(function (data) {
            state.bootstrap = data;
            if (data && data.settings && data.settings.onboardingStep) {
                var incomplete = (data.wizard || []).find(function (step) {
                    return !step.completed;
                });
                state.wizardStep = incomplete ? incomplete.id : 6;
            }
            if (state.tab === 'overview' && data.connected) {
                return loadAnalytics().then(render);
            }
            if (state.tab === 'transactions' && data.connected) {
                return loadCharges(false).then(render);
            }
            if (state.tab === 'tools') {
                return loadDiagnostics().then(render);
            }
            render();
        }).catch(function (err) {
            root.innerHTML = '<div class="np-content"><div class="np-banner is-danger"><div class="np-banner-text"><strong>Error cargando NemiPay</strong><span>' + escHtml(err.message) + '</span></div></div></div>';
        });
    }

    function loadAnalytics() {
        if (!state.bootstrap || !state.bootstrap.connected) {
            state.analytics = null;
            return Promise.resolve();
        }
        return apiRequest('/analytics?days=' + encodeURIComponent(state.analyticsDays)).then(function (data) {
            state.analytics = data;
        }).catch(function (err) {
            showToast(err.message, 'error');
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
        return apiRequest('/diagnostics').then(function (data) {
            state.diagnostics = data;
        }).catch(function (err) {
            showToast(err.message, 'error');
        });
    }

    function switchTab(tab) {
        state.tab = tab;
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
        render();
    }

    function renderChartSvg(series) {
        var pts = Array.isArray(series) ? series : [];
        if (pts.length === 0) {
            return '<div class="np-empty">Sin movimientos en el periodo seleccionado.</div>';
        }
        var width = Math.max(520, pts.length * 40);
        var height = 210;
        var padBottom = 34;
        var padTop = 18;
        var usableH = height - padBottom - padTop;
        var maxVal = 100;
        pts.forEach(function (p) {
            var val = Number(p.confirmedCents || 0);
            if (val > maxVal) maxVal = val;
        });

        var slotW = (width - 24) / pts.length;
        var barW = Math.max(12, Math.min(28, slotW - 10));
        var svg = '<svg class="np-chart-svg" viewBox="0 0 ' + width + ' ' + height + '" role="img" aria-label="Gráfica de ventas confirmadas">';
        svg += '<defs><linearGradient id="npBarGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#941EFF"/><stop offset="100%" stop-color="#7200D9"/></linearGradient></defs>';
        svg += '<line x1="12" y1="' + (height - padBottom) + '" x2="' + (width - 12) + '" y2="' + (height - padBottom) + '" stroke="#E8E1F5" stroke-width="1" />';

        pts.forEach(function (p, idx) {
            var val = Number(p.confirmedCents || 0);
            var h = val > 0 ? Math.max(6, Math.round((val / maxVal) * usableH)) : 3;
            var x = Math.round(12 + idx * slotW + (slotW - barW) / 2);
            var y = height - padBottom - h;
            var dateLabel = String(p.date || '').slice(5);
            var tip = escHtml(p.date + ': ' + formatMxnFromCents(val) + ' (' + (p.confirmedCount || 0) + ' pagados)');
            svg += '<g>';
            svg += '<title>' + tip + '</title>';
            svg += '<rect x="' + x + '" y="' + y + '" width="' + barW + '" height="' + h + '" rx="5" fill="' + (val > 0 ? 'url(#npBarGrad)' : '#EDE7F8') + '"/>';
            if (pts.length <= 16 || idx % 2 === 0) {
                svg += '<text x="' + (x + barW / 2) + '" y="' + (height - 12) + '" text-anchor="middle" font-size="10" fill="#645E80">' + escHtml(dateLabel) + '</text>';
            }
            svg += '</g>';
        });

        svg += '</svg>';
        return '<div class="np-chart-wrap">' + svg + '</div>';
    }

    function renderOverview() {
        var b = state.bootstrap;
        if (!b.connected) {
            return '<div class="np-card">'
                + '<h3 class="np-card-title">Bienvenido a NemiPay CoDi para WooCommerce</h3>'
                + '<p class="np-card-sub">Conecta tu tienda con AWS y tu API Key de Pey en minutos usando el Asistente guiado de 6 pasos.</p>'
                + '<div style="margin-top:16px;"><button type="button" class="np-btn np-btn-primary" data-go-tab="wizard">Iniciar Asistente de Configuración</button></div>'
                + '</div>';
        }

        var st = b.status || {};
        var bannerHtml = '';
        if (!st.readyForPayments || !b.woocommerce.gatewayEnabled) {
            bannerHtml = '<div class="np-banner">'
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
        var totalTx = Number(a.totalConfirmedCount || 0) + Number(a.totalPendingCount || 0) + Number(a.totalFailedCount || 0) + Number(a.totalExpiredCount || 0);

        var recentHtml = '<div class="np-empty">Aún no hay cobros CoDi registrados.</div>';
        if (Array.isArray(a.recentCharges) && a.recentCharges.length > 0) {
            recentHtml = '<div class="np-activity-list">' + a.recentCharges.slice(0, 6).map(function (c) {
                return '<div class="np-activity-item">'
                    + '<div>'
                    + '<strong>Pedido #' + escHtml(c.wcOrderNumber || c.wcOrderId) + '</strong>'
                    + '<div class="np-card-sub">' + escHtml(c.customerName || '') + ' · ' + formatDateTime(c.createdAt) + '</div>'
                    + '</div>'
                    + '<div style="text-align:right;">'
                    + '<div style="font-weight:700;margin-bottom:3px;">' + escHtml(formatMxnFromCents(c.amountCents)) + '</div>'
                    + statusBadge(c.status)
                    + '</div>'
                    + '</div>';
            }).join('') + '</div>';
        }

        return bannerHtml
            + '<div class="np-kpi-grid">'
            + '<div class="np-card"><div class="np-kpi-label">Ventas del día</div><div class="np-kpi-value">' + escHtml(formatMxnFromCents(a.todayCents)) + '</div><div class="np-kpi-meta">' + escHtml(a.todayCount) + ' pagos confirmados hoy</div></div>'
            + '<div class="np-card"><div class="np-kpi-label">Ventas de la semana</div><div class="np-kpi-value">' + escHtml(formatMxnFromCents(a.weekCents)) + '</div><div class="np-kpi-meta">' + escHtml(a.weekCount) + ' pagos últimos 7 días</div></div>'
            + '<div class="np-card"><div class="np-kpi-label">Ventas del mes</div><div class="np-kpi-value">' + escHtml(formatMxnFromCents(a.monthCents)) + '</div><div class="np-kpi-meta">' + escHtml(a.monthCount) + ' pagos últimos 30 días</div></div>'
            + '<div class="np-card"><div class="np-kpi-label">Total transacciones</div><div class="np-kpi-value">' + escHtml(totalTx) + '</div><div class="np-kpi-meta">' + escHtml(a.totalConfirmedCount) + ' confirmados · ' + escHtml(a.totalPendingCount) + ' pendientes · ' + escHtml((a.totalFailedCount || 0) + (a.totalExpiredCount || 0)) + ' fallidos/exp.</div></div>'
            + '</div>'
            + '<div class="np-two-col">'
            + '<div class="np-card">'
            + '<div class="np-card-header">'
            + '<div><h3 class="np-card-title">Ingresos CoDi por día</h3><p class="np-card-sub">Confirmaciones verificadas vía Standard Webhooks</p></div>'
            + '<div class="np-bar-group">'
            + [7, 14, 30].map(function (d) {
                return '<button type="button" class="np-btn np-btn-sm ' + (state.analyticsDays === d ? 'np-btn-primary' : 'np-btn-ghost') + '" data-days="' + d + '">' + d + 'd</button>';
            }).join('')
            + '</div>'
            + '</div>'
            + renderChartSvg(a.series)
            + '</div>'
            + '<div class="np-card">'
            + '<div class="np-card-header"><div><h3 class="np-card-title">Actividad reciente</h3><p class="np-card-sub">Últimos intentos de cobro</p></div><button type="button" class="np-btn np-btn-secondary np-btn-sm" data-go-tab="transactions">Ver todo</button></div>'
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
                var orderLink = item.orderEditUrl
                    ? '<a href="' + escHtml(item.orderEditUrl) + '">#' + escHtml(item.wcOrderNumber || item.wcOrderId) + '</a>'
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
            + '<div class="np-card-header"><div><h3 class="np-card-title">Transacciones CoDi</h3><p class="np-card-sub">Cobros aislados por tu Tenant ID en AWS DynamoDB</p></div>'
            + '<button type="button" class="np-btn np-btn-secondary np-btn-sm" id="np-refresh-charges">Actualizar</button></div>'
            + '<form class="np-filters" id="np-charges-filter-form">'
            + '<input type="search" class="np-input" id="np-filter-q" placeholder="Pedido, QR ID o referencia..." value="' + escHtml(f.q) + '">'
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
        var s = b.settings || {};
        var st = b.status || {};
        var wc = b.woocommerce || {};
        var ba = st.bankAccount || null;

        return '<div class="np-settings-grid">'
            + '<div class="np-card">'
            + '<div class="np-card-header"><div><h3 class="np-card-title">Conexión y credenciales Pey (BYOK)</h3><p class="np-card-sub">Las claves se cifran en AWS Secrets Manager y nunca se devuelven al navegador.</p></div></div>'
            + '<div class="np-field"><label>URL del backend AWS NemiPay</label><input type="url" class="np-input" id="np-set-api-url" value="' + escHtml(s.apiBaseUrl) + '"></div>'
            + '<div class="np-field"><label>Tenant ID asignado</label><div class="np-copy-box"><div class="np-code-box">' + escHtml(s.tenantId || 'No conectado aún') + '</div></div></div>'
            + '<div class="np-field"><label>URL única de Webhook para portal.pey.mx</label><div class="np-copy-box"><div class="np-code-box">' + escHtml(s.webhookUrl || 'Disponible tras conectar') + '</div><button type="button" class="np-btn np-btn-secondary np-btn-sm" data-copy="' + escHtml(s.webhookUrl) + '">Copiar</button></div></div>'
            + '<form id="np-settings-pey-form">'
            + '<div class="np-field"><label>API Key de Pey (' + (st.peyApiKeyConfigured ? 'Configurada — escribe solo para reemplazar' : 'Pendiente') + ')</label><input type="password" class="np-input" id="np-set-pey-key" autocomplete="new-password" placeholder="pey_live_... / Bearer Key"></div>'
            + '<div class="np-field"><label>Webhook Signing Secret (' + (st.peyWebhookSecretConfigured ? 'Configurado — escribe solo para reemplazar' : 'Pendiente') + ')</label><input type="password" class="np-input" id="np-set-whsec" autocomplete="new-password" placeholder="whsec_..."></div>'
            + '<div class="np-field"><label>Modo de cuenta receptora CoDi</label><select class="np-select" id="np-set-ba-mode">'
            + '<option value="API_KEY_DEFAULT"' + (s.bankAccountMode === 'API_KEY_DEFAULT' ? ' selected' : '') + '>Cuenta default configurada en portal.pey.mx</option>'
            + '<option value="REGISTERED_BANK_ACCOUNT"' + (s.bankAccountMode === 'REGISTERED_BANK_ACCOUNT' ? ' selected' : '') + '>CLABE registrada vía API Pey (/bank-account)</option>'
            + '</select></div>'
            + '<div class="np-field"><label>Expiración del QR CoDi (segundos, 360 - 86400)</label><input type="number" min="360" max="86400" class="np-input" id="np-set-ttl" value="' + escHtml(s.checkoutTtlSeconds || 600) + '"></div>'
            + '<label class="np-checkbox-row"><input type="checkbox" id="np-set-debug"' + (s.debugLogging ? ' checked' : '') + '><span>Habilitar logs detallados (siempre sanitizados sin secretos)</span></label>'
            + '<label class="np-checkbox-row"><input type="checkbox" id="np-set-uninstall"' + (s.removeDataOnUninstall ? ' checked' : '') + '><span>Eliminar opciones locales de NemiPay al desinstalar el plugin</span></label>'
            + '<div style="margin-top:14px;display:flex;gap:10px;flex-wrap:wrap;">'
            + (b.connected
                ? '<button type="submit" class="np-btn np-btn-primary">Guardar configuración en AWS</button>'
                : '<button type="button" class="np-btn np-btn-primary" data-go-tab="wizard">Conectar tienda primero</button>')
            + '</div></form></div>'

            + '<div class="np-card">'
            + '<div class="np-card-header"><div><h3 class="np-card-title">Cuenta Bancaria CoDi y Pasarela WooCommerce</h3><p class="np-card-sub">Estado real devuelto por Pey sin asumir activación</p></div></div>'
            + '<div style="padding:12px;border-radius:12px;background:#FAF7FF;border:1px solid #E8E1F5;margin-bottom:16px;">'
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
            + '<button type="button" class="np-btn np-btn-ghost np-btn-sm" id="np-fill-test-clabe">Usar CLABE de prueba oficial Pey</button>'
            + '</div></form>'
            + '<hr style="border:none;border-top:1px solid #EFE7FA;margin:16px 0;">'
            + '<form id="np-settings-gateway-form">'
            + '<h4 style="margin:0 0 10px;">Opciones de Checkout WooCommerce</h4>'
            + '<label class="np-checkbox-row"><input type="checkbox" id="np-gw-enabled"' + (wc.gatewayEnabled ? ' checked' : '') + '><span>Habilitar NemiPay CoDi (QR) en el checkout</span></label>'
            + '<div class="np-field"><label>Título visible al comprador</label><input type="text" class="np-input" id="np-gw-title" value="' + escHtml(wc.gatewayTitle) + '"></div>'
            + '<div class="np-field"><label>Descripción</label><textarea rows="2" class="np-textarea" id="np-gw-desc">' + escHtml(wc.gatewayDescription) + '</textarea></div>'
            + '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">'
            + '<button type="submit" class="np-btn np-btn-primary">Guardar método WooCommerce</button>'
            + '<a class="np-btn np-btn-ghost np-btn-sm" href="' + escHtml(wc.wcSettingsUrl) + '">Abrir en WooCommerce</a>'
            + '</div></form></div>'

            + '<div class="np-card">'
            + '<div class="np-card-header"><div><h3 class="np-card-title">Rotación segura de credenciales WP &lt;-&gt; AWS</h3><p class="np-card-sub">Soporta ventana de gracia dual para callbacks en tránsito sin tiempo muerto.</p></div></div>'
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
            return '<div class="np-card"><div class="np-empty">Cargando diagnóstico y registros...</div></div>';
        }
        var checksRows = (d.checks || []).map(function (c) {
            return '<tr>'
                + '<td><strong>' + escHtml(c.label) + '</strong><div class="np-card-sub">' + escHtml(c.detail) + '</div></td>'
                + '<td>' + escHtml(c.value) + '</td>'
                + '<td><span class="np-badge ' + (c.ok ? 'is-confirmed' : 'is-pending') + '">' + (c.ok ? 'OK' : 'Revisar') + '</span></td>'
                + '</tr>';
        }).join('');

        var localLogsHtml = (d.localLogs && d.localLogs.length)
            ? d.localLogs.map(function (l) {
                return '<div class="np-activity-item"><div><strong>[' + escHtml(l.level) + '] ' + escHtml(l.message) + '</strong><div class="np-card-sub np-mono">' + escHtml(JSON.stringify(l.context || {})) + '</div></div><span class="np-card-sub">' + escHtml(formatDateTime(l.timestamp)) + '</span></div>';
            }).join('')
            : '<div class="np-empty">Sin eventos locales registrados aún.</div>';

        var auditHtml = (d.auditLogs && d.auditLogs.length)
            ? d.auditLogs.map(function (a) {
                return '<div class="np-activity-item"><div><strong>' + escHtml(a.action) + '</strong> (' + escHtml(a.actor) + ')<div class="np-card-sub np-mono">' + escHtml(a.targetId || '') + ' · ' + escHtml(JSON.stringify(a.details || {})) + '</div></div><div>' + statusBadge(a.result) + '<div class="np-card-sub">' + escHtml(formatDateTime(a.timestamp)) + '</div></div></div>';
            }).join('')
            : '<div class="np-empty">Conecta tu tienda para consultar la auditoría en DynamoDB.</div>';

        return '<div class="np-card" style="margin-bottom:18px;">'
            + '<div class="np-card-header"><div><h3 class="np-card-title">Diagnóstico del Plugin y Conexión Pey</h3><p class="np-card-sub">Verificación en tiempo real sin exponer secretos</p></div>'
            + '<div style="display:flex;gap:8px;flex-wrap:wrap;">'
            + '<button type="button" class="np-btn np-btn-primary np-btn-sm" id="np-tool-test-conn">Probar conexión Pey</button>'
            + '<button type="button" class="np-btn np-btn-secondary np-btn-sm" id="np-tool-refresh-diag">Refrescar diagnóstico</button>'
            + '<button type="button" class="np-btn np-btn-ghost np-btn-sm" id="np-tool-clear-logs">Limpiar logs locales</button>'
            + '</div></div>'
            + '<div class="np-table-wrap"><table class="np-table"><thead><tr><th>Verificación</th><th>Valor</th><th>Estado</th></tr></thead><tbody>' + checksRows + '</tbody></table></div>'
            + '</div>'
            + '<div class="np-two-col">'
            + '<div class="np-card"><div class="np-card-header"><h3 class="np-card-title">Logs locales WooCommerce (sanitizados)</h3></div><div class="np-activity-list">' + localLogsHtml + '</div></div>'
            + '<div class="np-card"><div class="np-card-header"><h3 class="np-card-title">Auditoría AWS DynamoDB</h3></div><div class="np-activity-list">' + auditHtml + '</div></div>'
            + '</div>';
    }

    function renderWizardStepBody(stepId) {
        var b = state.bootstrap;
        var s = b.settings || {};
        var st = b.status || {};
        var wc = b.woocommerce || {};

        if (stepId === 1) {
            return '<h3 class="np-card-title">Paso 1 · Bienvenida a NemiPay CoDi</h3>'
                + '<p class="np-card-sub">Recibe pagos CoDi sin comisiones en tu tienda WooCommerce usando la API oficial de Pey.</p>'
                + '<div class="np-detail-grid">'
                + '<div class="np-detail-cell"><small>Tienda detectada</small><strong>' + escHtml(wc.storeName || 'WordPress') + '</strong></div>'
                + '<div class="np-detail-cell"><small>Moneda WooCommerce</small><strong>' + escHtml(wc.currency || 'N/A') + ' ' + (wc.currency === 'MXN' ? '✓' : '(Cambia a MXN)') + '</strong></div>'
                + '<div class="np-detail-cell"><small>HPOS</small><strong>' + (wc.hposEnabled ? 'Activo y compatible' : 'Legacy CPT (compatible)') + '</strong></div>'
                + '<div class="np-detail-cell"><small>HTTPS</small><strong>' + (wc.isHttps ? 'HTTPS Activo' : 'HTTP Local') + '</strong></div>'
                + '</div>'
                + '<button type="button" class="np-btn np-btn-primary" data-wizard-next="2">Continuar al Paso 2</button>';
        }

        if (stepId === 2) {
            return '<h3 class="np-card-title">Paso 2 · Conectar cuenta de tienda</h3>'
                + '<p class="np-card-sub">Registra un identificador único y llaves HMAC para tu tienda.</p>'
                + (b.connected
                    ? '<div class="np-banner is-success"><div class="np-banner-text"><strong>Tienda conectada correctamente</strong><span>Tenant ID: ' + escHtml(s.tenantId) + '</span></div><button type="button" class="np-btn np-btn-primary np-btn-sm" data-wizard-next="3">Continuar al Paso 3</button></div>'
                    : '<form id="np-wiz-connect-form"><div class="np-field"><label>URL Backend AWS NemiPay</label><input type="url" class="np-input" id="np-wiz-api-url" value="' + escHtml(s.apiBaseUrl) + '" required></div><div class="np-field"><label>Nombre comercial de tu tienda</label><input type="text" class="np-input" id="np-wiz-store-name" value="' + escHtml(wc.storeName) + '" required></div><button type="submit" class="np-btn np-btn-primary">Conectar tienda en AWS</button></form>');
        }

        if (stepId === 3) {
            return '<h3 class="np-card-title">Paso 3 · Credenciales Pey (API Key segura)</h3>'
                + '<p class="np-card-sub">Genera tu API Key en <code>portal.pey.mx</code>.</p>'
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
            return '<h3 class="np-card-title">Paso 4 · Registrar integración de Webhooks (Standard Webhooks)</h3>'
                + '<p class="np-card-sub">En <code>portal.pey.mx → Desarrollador → Webhooks</code>, pega exactamente esta URL y copia tu secreto <code>whsec_...</code> abajo.</p>'
                + '<div class="np-field"><label>Tu URL de Webhook exclusiva (no compartir)</label><div class="np-copy-box"><div class="np-code-box">' + escHtml(s.webhookUrl || 'Conecta el Paso 2 primero') + '</div><button type="button" class="np-btn np-btn-secondary np-btn-sm" data-copy="' + escHtml(s.webhookUrl) + '">Copiar URL</button></div></div>'
                + '<form id="np-wiz-whsec-form">'
                + '<div class="np-field"><label>Webhook Secret de Pey (' + (st.peyWebhookSecretConfigured ? 'Configurado — ingresa para actualizar' : 'Requerido') + ')</label><input type="password" class="np-input" id="np-wiz-whsec" autocomplete="new-password" placeholder="whsec_..." ' + (!b.connected ? 'disabled' : '') + '></div>'
                + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
                + '<button type="submit" class="np-btn np-btn-primary"' + (!b.connected ? ' disabled' : '') + '>Guardar Webhook Secret</button>'
                + (st.peyWebhookSecretConfigured ? '<button type="button" class="np-btn np-btn-secondary" data-wizard-next="5">Ir al Paso 5</button>' : '')
                + '</div></form>';
        }

        if (stepId === 5) {
            return '<h3 class="np-card-title">Paso 5 · Verificar conexión real con Pey</h3>'
                + '<p class="np-card-sub">Verificamos automáticamente la información de tu cuenta con Pey para confirmar que esté lista para operar.</p>'
                + '<div style="padding:14px;border-radius:12px;background:#FAF7FF;border:1px solid #E8E1F5;margin:14px 0;">'
                + '<div><strong>Conectividad API Pey:</strong> ' + (st.peyConnectivityOk ? statusBadge('ACTIVE') : statusBadge('PENDING')) + '</div>'
                + '<div class="np-help" style="margin-top:6px;">' + escHtml(st.peyConnectivityMessage || 'Haz clic en "Probar conexión real" para verificar tus credenciales.') + '</div>'
                + '</div>'
                + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
                + '<button type="button" class="np-btn np-btn-primary" id="np-wiz-test-btn"' + (!b.connected ? ' disabled' : '') + '>Probar conexión real con Pey</button>'
                + (st.readyForPayments ? '<button type="button" class="np-btn np-btn-secondary" data-wizard-next="6">Ir al Paso 6</button>' : '')
                + '</div>';
        }

        return '<h3 class="np-card-title">Paso 6 · Activar NemiPay CoDi en WooCommerce</h3>'
            + '<p class="np-card-sub">Habilita la pasarela en WooCommerce para que tus clientes puedan pagar pedidos completos en MXN escaneando códigos QR CoDi.</p>'
            + '<div style="margin:14px 0;">Estado actual de la pasarela: ' + (wc.gatewayEnabled ? statusBadge('ACTIVE') : statusBadge('PENDING')) + '</div>'
            + '<div style="display:flex;gap:10px;flex-wrap:wrap;">'
            + '<button type="button" class="np-btn np-btn-primary" id="np-wiz-enable-btn">' + (wc.gatewayEnabled ? 'Pasarela Activa (Reconfirmar)' : 'Activar NemiPay en WooCommerce') + '</button>'
            + '<button type="button" class="np-btn np-btn-secondary" data-go-tab="overview">Ir al Panel Resumen</button>'
            + '</div>';
    }

    function renderWizard() {
        var steps = (state.bootstrap && state.bootstrap.wizard) || [];
        var doneCount = steps.filter(function (x) {
            return x.completed;
        }).length;

        var stepperHtml = steps.map(function (st) {
            var cls = 'np-step-item' + (st.completed ? ' is-done' : '') + (state.wizardStep === st.id ? ' is-current' : '');
            return '<button type="button" class="' + cls + '" data-wizard-step="' + st.id + '">'
                + '<span class="np-step-num">' + (st.completed ? '✓' : escHtml(st.id)) + '</span>'
                + '<span class="np-step-meta"><strong>' + escHtml(st.title) + '</strong><span>' + escHtml(st.detail) + '</span></span>'
                + '</button>';
        }).join('');

        return '<div class="np-banner"><div class="np-banner-text"><strong>Progreso de instalación NemiPay</strong><span>' + doneCount + ' de 6 pasos completados</span></div></div>'
            + '<div class="np-wizard-layout">'
            + '<div class="np-stepper">' + stepperHtml + '</div>'
            + '<div class="np-card">' + renderWizardStepBody(state.wizardStep) + '</div>'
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
            + (c.orderEditUrl ? '<a class="np-btn np-btn-ghost np-btn-sm" href="' + escHtml(c.orderEditUrl) + '">Abrir pedido WooCommerce</a>' : '')
            + '</div></div></div>';
    }

    function render() {
        if (!state.bootstrap) {
            return;
        }
        var b = state.bootstrap;
        var st = b.status || {};
        var pillDotClass = !b.connected ? 'is-err' : (st.readyForPayments && b.woocommerce.gatewayEnabled ? '' : 'is-warn');
        var pillLabel = !b.connected
            ? 'Sin conectar a AWS'
            : (st.readyForPayments && b.woocommerce.gatewayEnabled ? 'CoDi Activo y Listo' : 'Configuración incompleta');

        var tabs = [
            ['overview', 'Resumen'],
            ['transactions', 'Transacciones'],
            ['settings', 'Configuración'],
            ['tools', 'Herramientas'],
            ['wizard', 'Asistente (6 pasos)'],
        ];

        var bodyHtml = '';
        if (state.tab === 'overview') bodyHtml = renderOverview();
        else if (state.tab === 'transactions') bodyHtml = renderTransactions();
        else if (state.tab === 'settings') bodyHtml = renderSettings();
        else if (state.tab === 'tools') bodyHtml = renderTools();
        else bodyHtml = renderWizard();

        root.innerHTML = ''
            + '<div class="np-topbar">'
            + '<div class="np-brand">'
            + '<img class="np-brand-logo" src="' + escHtml(cfg.logoUrl) + '" alt="NemiPay">'
            + '<div><h1 class="np-brand-title">NemiPay CoDi</h1><p class="np-brand-sub">Pagos instantáneos WooCommerce · API oficial Pey · AWS Multitenant</p></div>'
            + '</div>'
            + '<div class="np-topbar-actions">'
            + '<span class="np-pill"><span class="np-pill-dot ' + pillDotClass + '"></span>' + escHtml(pillLabel) + '</span>'
            + '<button type="button" class="np-btn np-btn-ghost np-btn-sm" data-go-tab="wizard">Asistente</button>'
            + '</div></div>'
            + '<div class="np-tabs">'
            + tabs.map(function (t) {
                return '<button type="button" class="np-tab-btn ' + (state.tab === t[0] ? 'is-active' : '') + '" data-go-tab="' + t[0] + '">' + escHtml(t[1]) + '</button>';
            }).join('')
            + '</div>'
            + '<div class="np-content">' + bodyHtml + '</div>'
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

        var settingsPeyForm = document.getElementById('np-settings-pey-form');
        if (settingsPeyForm) {
            settingsPeyForm.addEventListener('submit', function (e) {
                e.preventDefault();
                apiRequest('/pey-config', {
                    method: 'PUT',
                    body: {
                        apiBaseUrl: document.getElementById('np-set-api-url').value.trim(),
                        peyApiKey: document.getElementById('np-set-pey-key').value.trim(),
                        peyWebhookSecret: document.getElementById('np-set-whsec').value.trim(),
                        bankAccountMode: document.getElementById('np-set-ba-mode').value,
                        checkoutTtlSeconds: Number(document.getElementById('np-set-ttl').value || 600),
                        debugLogging: document.getElementById('np-set-debug').checked,
                        removeDataOnUninstall: document.getElementById('np-set-uninstall').checked,
                    },
                }).then(function () {
                    showToast('Configuración guardada en AWS.', 'success');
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
                apiRequest('/test-connection', { method: 'POST', body: {} }).then(function (data) {
                    showToast((data.status && data.status.peyConnectivityMessage) || 'Prueba ejecutada.', data.status && data.status.peyConnectivityOk ? 'success' : 'error');
                    return Promise.all([loadBootstrap(), loadDiagnostics()]);
                }).then(render).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }

        var toolRefreshBtn = document.getElementById('np-tool-refresh-diag');
        if (toolRefreshBtn) {
            toolRefreshBtn.addEventListener('click', function () {
                loadDiagnostics().then(render);
            });
        }

        var toolClearBtn = document.getElementById('np-tool-clear-logs');
        if (toolClearBtn) {
            toolClearBtn.addEventListener('click', function () {
                apiRequest('/logs/clear', { method: 'POST', body: {} }).then(function () {
                    showToast('Logs locales limpiados.', 'success');
                    return loadDiagnostics();
                }).then(render).catch(function (err) {
                    showToast(err.message, 'error');
                });
            });
        }
    }

    loadBootstrap();
})();
