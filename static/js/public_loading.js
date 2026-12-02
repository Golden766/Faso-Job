(function () {
  'use strict';

  /* Etat d'origine des boutons, conservé pour restaurer le libellé après un
     retour navigateur (bfcache) ou un envoi annulé par une validation. */
  const originalButtons = new WeakMap();

  const applyButtonLoadingState = (button) => {
    if (!(button instanceof HTMLButtonElement) || button.disabled) {
      return;
    }

    if (!originalButtons.has(button)) {
      originalButtons.set(button, {
        html: button.innerHTML,
        ariaBusy: button.getAttribute('aria-busy'),
        ariaLabel: button.getAttribute('aria-label'),
        disabled: button.disabled,
      });
    }

    button.setAttribute('aria-busy', 'true');
    button.classList.add('is-loading');
    button.disabled = true;

    const label = button.querySelector('.fj-btn__label');
    if (label) {
      label.textContent = 'Chargement…';
    } else if (button.hasAttribute('aria-label')) {
      /* Bouton icône seule : on garde une cible de 44 px avec un spinner. */
      button.setAttribute('aria-label', 'Chargement…');
      button.innerHTML = '<span class="fj-spinner" aria-hidden="true"></span>';
    } else {
      button.innerHTML =
        '<span class="fj-btn__label">Chargement…</span><span class="fj-spinner" aria-hidden="true"></span>';
    }
  };

  const resetButton = (button) => {
    const original = originalButtons.get(button);
    if (!original) {
      return;
    }

    button.innerHTML = original.html;

    if (original.ariaBusy === null) {
      button.removeAttribute('aria-busy');
    } else {
      button.setAttribute('aria-busy', original.ariaBusy);
    }

    if (original.ariaLabel === null) {
      button.removeAttribute('aria-label');
    } else {
      button.setAttribute('aria-label', original.ariaLabel);
    }

    button.disabled = original.disabled;
    button.classList.remove('is-loading');
    originalButtons.delete(button);
  };

  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('form').forEach((form) => {
      form.addEventListener('submit', (event) => {
        if (form.dataset.skipLoader === 'true') {
          return;
        }

        /* Les autres écouteurs (multipas, contrôles) peuvent annuler l'envoi :
           on n'affiche l'état qu'une fois la décision connue. */
        queueMicrotask(() => {
          if (event.defaultPrevented) {
            return;
          }

          const button = event.submitter instanceof HTMLButtonElement
            ? event.submitter
            : form.querySelector('button[type="submit"]');

          if (button) {
            applyButtonLoadingState(button);
          }
        });
      });
    });

    /* Le retour navigateur restaure le DOM depuis le cache : le bouton doit
       retrouver son libellé et redevenir utilisable. */
    window.addEventListener('pageshow', () => {
      document.querySelectorAll('button.is-loading').forEach(resetButton);
    });
  });
})();
