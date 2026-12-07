(function () {
  'use strict';

  if (typeof window === 'undefined' || !window.nemipayCheckoutConfig) {
    return;
  }

  var cfg = window.nemipayCheckoutConfig;
  var statusBanner = document.getElementById('nemipay-status-banner');
  var statusText = document.getElementById('nemipay-status-text');
  var spinner = document.getElementById('nemipay-spinner');
  var countdownEl = document.getElementById('nemipay-countdown');
  var qrImg = document.getElementById('nemipay-qr-img');
  var qrPlaceholder = document.getElementById('nemipay-qr-placeholder');
  var checkBtn = document.getElementById('nemipay-check-now');
  var regenBtn = document.getElementById('nemipay-regenerate-qr');

  var expiresAtMs = cfg.expiresAt ? Date.parse(cfg.expiresAt) : 0;
  var stopped = false;
  var pollTimer = null;
  var countdownTimer = null;
  var pollInFlight = false;
  var pollStartedAt = Date.now();
  var TERMINAL_STATUSES = {
    CONFIRMED: true,
    EXPIRED: true,
    CANCELLED: true,
    FAILED: true,
    UNDER_REVIEW: true,
  };

  function isSafeSameOriginUrl(url) {
    if (!url || typeof url !== 'string') {
      return false;
    }
    try {
      var parsed = new URL(url, window.location.origin);
      return parsed.origin === window.location.origin && (parsed.protocol === 'https:' || parsed.protocol === 'http:');
    } catch (e) {
      return false;
    }
  }

  function isValidBase64Png(str) {
    return typeof str === 'string' && str.length > 0 && /^[A-Za-z0-9+/=\r\n]+$/.test(str);
  }

  function nextPollDelayMs() {
    var elapsedMs = Date.now() - pollStartedAt;
    var base = Number(cfg.pollIntervalMs || 5000);
    if (elapsedMs > 300000) {
      return Math.max(base, 12000);
    }
    if (elapsedMs > 120000) {
      return Math.max(base, 8000);
    }
    return base;
  }

  function clearPollTimer() {
    if (pollTimer) {
      window.clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function stopAllTimers() {
    stopped = true;
    clearPollTimer();
    if (countdownTimer) {
      window.clearInterval(countdownTimer);
      countdownTimer = null;
    }
  }

  function scheduleNextPoll() {
    clearPollTimer();
    if (stopped || document.hidden) {
      return;
    }
    pollTimer = window.setTimeout(function () {
      pollStatus(false);
    }, nextPollDelayMs());
  }

  function setStatus(text, stateClass) {
    if (statusText) {
      statusText.textContent = text;
    }
    if (statusBanner) {
      statusBanner.classList.remove('is-confirmed', 'is-expired');
      if (stateClass) {
        statusBanner.classList.add(stateClass);
      }
    }
    if (spinner) {
      spinner.style.display = stateClass ? 'none' : 'inline-block';
    }
  }

  function updateCountdown() {
    if (!countdownEl || !expiresAtMs || Number.isNaN(expiresAtMs)) {
      return;
    }
    var diffSec = Math.max(0, Math.floor((expiresAtMs - Date.now()) / 1000));
    var mins = String(Math.floor(diffSec / 60)).padStart(2, '0');
    var secs = String(diffSec % 60).padStart(2, '0');
    countdownEl.textContent = mins + ':' + secs;

    if (diffSec === 0 && !stopped) {
      setStatus(cfg.i18n.expired, 'is-expired');
    }
  }

  async function pollStatus(manual) {
    if (stopped || pollInFlight) {
      return;
    }
    pollInFlight = true;
    clearPollTimer();

    if (manual && checkBtn) {
      checkBtn.disabled = true;
      setStatus(cfg.i18n.checking, '');
    }

    var targetUrl = cfg.statusUrl;
    if (manual) {
      targetUrl += (targetUrl.indexOf('?') === -1 ? '?' : '&') + 'force=1';
    }

    try {
      var res = await window.fetch(targetUrl, {
        method: 'GET',
        credentials: 'same-origin',
        headers: {
          'X-WP-Nonce': cfg.nonce,
          'X-NemiPay-Order-Key': cfg.orderKey || '',
          Accept: 'application/json',
        },
      });
      if (!res.ok) {
        throw new Error('HTTP ' + res.status);
      }
      var data = await res.json();

      if (data.expiresAt) {
        expiresAtMs = Date.parse(data.expiresAt);
      }

      if (data.paid && isSafeSameOriginUrl(data.redirectUrl)) {
        stopAllTimers();
        setStatus(cfg.i18n.confirmed, 'is-confirmed');
        window.setTimeout(function () {
          window.location.assign(data.redirectUrl);
        }, 700);
        return;
      }

      if (data.status && TERMINAL_STATUSES[data.status]) {
        stopAllTimers();
        setStatus(cfg.i18n.expired, 'is-expired');
        return;
      }

      setStatus(cfg.i18n.waiting, '');
    } catch (e) {
      setStatus(cfg.i18n.error, '');
    } finally {
      pollInFlight = false;
      if (manual && checkBtn) {
        checkBtn.disabled = false;
      }
      if (!stopped) {
        scheduleNextPoll();
      }
    }
  }

  async function regenerateQr() {
    if (!regenBtn) {
      return;
    }
    regenBtn.disabled = true;
    clearPollTimer();
    setStatus(cfg.i18n.regenerating, '');

    try {
      var res = await window.fetch(cfg.regenerateUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'X-WP-Nonce': cfg.nonce,
          'X-NemiPay-Order-Key': cfg.orderKey || '',
          Accept: 'application/json',
        },
      });
      if (!res.ok) {
        throw new Error('HTTP ' + res.status);
      }
      var data = await res.json();
      if (data.paid && isSafeSameOriginUrl(data.redirectUrl)) {
        stopAllTimers();
        setStatus(cfg.i18n.confirmed, 'is-confirmed');
        window.location.assign(data.redirectUrl);
        return;
      }
      if (isValidBase64Png(data.qrImage) && qrImg) {
        qrImg.src = 'data:image/png;base64,' + data.qrImage;
        qrImg.classList.remove('nemipay-hidden');
        if (qrPlaceholder) {
          qrPlaceholder.style.display = 'none';
        }
      }
      if (data.expiresAt) {
        expiresAtMs = Date.parse(data.expiresAt);
        updateCountdown();
      }
      stopped = false;
      pollStartedAt = Date.now();
      if (!countdownTimer) {
        countdownTimer = window.setInterval(updateCountdown, 1000);
      }
      setStatus(cfg.i18n.waiting, '');
      scheduleNextPoll();
    } catch (e) {
      setStatus(cfg.i18n.error, '');
    } finally {
      regenBtn.disabled = false;
    }
  }

  if (checkBtn) {
    checkBtn.addEventListener('click', function () {
      pollStatus(true);
    });
  }

  if (regenBtn) {
    regenBtn.addEventListener('click', regenerateQr);
  }

  document.addEventListener('visibilitychange', function () {
    if (stopped) {
      return;
    }
    if (document.hidden) {
      clearPollTimer();
    } else {
      pollStatus(false);
    }
  });

  updateCountdown();
  countdownTimer = window.setInterval(updateCountdown, 1000);
  scheduleNextPoll();
})();
