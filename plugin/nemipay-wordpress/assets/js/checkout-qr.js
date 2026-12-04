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
    if (stopped) {
      return;
    }
    if (manual && checkBtn) {
      checkBtn.disabled = true;
      setStatus(cfg.i18n.checking, '');
    }

    try {
      var res = await window.fetch(cfg.statusUrl, {
        method: 'GET',
        credentials: 'same-origin',
        headers: {
          'X-WP-Nonce': cfg.nonce,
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

      if (data.paid && data.redirectUrl) {
        stopped = true;
        if (pollTimer) {
          window.clearInterval(pollTimer);
        }
        setStatus(cfg.i18n.confirmed, 'is-confirmed');
        window.setTimeout(function () {
          window.location.assign(data.redirectUrl);
        }, 700);
        return;
      }

      if (data.status === 'EXPIRED') {
        setStatus(cfg.i18n.expired, 'is-expired');
      } else {
        setStatus(cfg.i18n.waiting, '');
      }
    } catch (e) {
      setStatus(cfg.i18n.error, '');
    } finally {
      if (manual && checkBtn) {
        checkBtn.disabled = false;
      }
    }
  }

  async function regenerateQr() {
    if (stopped || !regenBtn) {
      return;
    }
    regenBtn.disabled = true;
    setStatus(cfg.i18n.regenerating, '');

    try {
      var res = await window.fetch(cfg.regenerateUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'X-WP-Nonce': cfg.nonce,
          Accept: 'application/json',
        },
      });
      var data = await res.json();
      if (data.paid && data.redirectUrl) {
        stopped = true;
        setStatus(cfg.i18n.confirmed, 'is-confirmed');
        window.location.assign(data.redirectUrl);
        return;
      }
      if (data.qrImage && qrImg) {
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
      setStatus(cfg.i18n.waiting, '');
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

  updateCountdown();
  window.setInterval(updateCountdown, 1000);
  pollTimer = window.setInterval(function () {
    pollStatus(false);
  }, cfg.pollIntervalMs || 4000);
})();
