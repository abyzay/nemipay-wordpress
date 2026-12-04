(function () {
  'use strict';

  if (
    typeof window === 'undefined' ||
    !window.wc ||
    !window.wc.wcBlocksRegistry ||
    !window.wc.wcSettings ||
    !window.wp ||
    !window.wp.element
  ) {
    return;
  }

  var registerPaymentMethod = window.wc.wcBlocksRegistry.registerPaymentMethod;
  var getSetting = window.wc.wcSettings.getSetting;
  var createElement = window.wp.element.createElement;
  var decodeEntities =
    window.wp.htmlEntities && typeof window.wp.htmlEntities.decodeEntities === 'function'
      ? window.wp.htmlEntities.decodeEntities
      : function (text) {
          return text || '';
        };
  var settings = getSetting('nemipay_codi_data', {});

  var labelText = decodeEntities(settings.title || 'Pago con CoDi (QR)');
  var descriptionText = decodeEntities(
    settings.description || 'Escanea el código QR CoDi desde la app de tu banco en México.'
  );

  function NemiPayLabel() {
    return createElement(
      'span',
      {
        style: {
          display: 'inline-flex',
          alignItems: 'center',
          gap: '8px',
          fontWeight: 600,
        },
      },
      settings.icon
        ? createElement('img', {
            src: settings.icon,
            alt: 'CoDi',
            style: { height: '20px', width: 'auto' },
          })
        : null,
      labelText
    );
  }

  function NemiPayContent() {
    return createElement(
      'div',
      {
        style: {
          padding: '10px 14px',
          borderRadius: '12px',
          backgroundColor: '#F5F0FF',
          border: '1px solid #DCC7FA',
          color: '#17123A',
          fontSize: '13px',
          lineHeight: '1.5',
        },
      },
      descriptionText
    );
  }

  registerPaymentMethod({
    name: 'nemipay_codi',
    label: createElement(NemiPayLabel, null),
    content: createElement(NemiPayContent, null),
    edit: createElement(NemiPayContent, null),
    canMakePayment: function () {
      return true;
    },
    ariaLabel: labelText,
    supports: {
      features: Array.isArray(settings.supports) ? settings.supports : ['products'],
    },
  });
})();
