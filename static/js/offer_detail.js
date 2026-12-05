document.addEventListener('DOMContentLoaded', () => {
  const buttons = document.querySelectorAll('[data-copy-link]');
  const status = document.querySelector('[data-share-status]');
  const feedback = document.querySelector('[data-share-feedback]');
  const feedbackMessage = feedback
    ? feedback.querySelector('[data-share-feedback-message]')
    : null;
  const successIcon = feedback
    ? feedback.querySelector('[data-share-feedback-success]')
    : null;
  const errorIcon = feedback
    ? feedback.querySelector('[data-share-feedback-error]')
    : null;
  let hideTimer = null;

  if (!buttons.length) {
    return;
  }

  // Message discret pour les lecteurs d'écran et alerte visible pour tous.
  const announce = (message, isError = false) => {
    if (status) {
      status.textContent = message;
    }

    if (!feedback || !feedbackMessage) {
      return;
    }

    window.clearTimeout(hideTimer);
    feedbackMessage.textContent = message;
    feedback.classList.toggle('fj-alert--success', !isError);
    feedback.classList.toggle('fj-alert--danger', isError);
    feedback.setAttribute('role', isError ? 'alert' : 'status');
    feedback.setAttribute('aria-live', isError ? 'assertive' : 'polite');
    if (successIcon) {
      successIcon.hidden = isError;
    }
    if (errorIcon) {
      errorIcon.hidden = !isError;
    }
    feedback.hidden = false;
    hideTimer = window.setTimeout(() => {
      feedback.hidden = true;
    }, 6000);
  };

  // Lien canonique de l'annonce, sans paramètres de suite éventuels.
  const shareUrl = (button) => {
    try {
      return new URL(
        button.dataset.shareUrl || window.location.href,
        window.location.origin,
      ).href;
    } catch (error) {
      return window.location.href;
    }
  };

  const copyWithFallback = (value) => {
    const field = document.createElement('input');
    field.value = value;
    field.setAttribute('readonly', '');
    field.style.position = 'fixed';
    field.style.opacity = '0';
    document.body.appendChild(field);
    field.select();
    let copied = false;
    try {
      copied = document.execCommand('copy');
    } finally {
      document.body.removeChild(field);
    }
    if (!copied) {
      throw new Error('copy-unavailable');
    }
  };

  buttons.forEach((button) => {
    button.addEventListener('click', async () => {
      const url = shareUrl(button);
      try {
        if (navigator.clipboard && window.isSecureContext) {
          try {
            await navigator.clipboard.writeText(url);
          } catch (error) {
            copyWithFallback(url);
          }
        } else {
          copyWithFallback(url);
        }
        announce('Lien de l’offre copié dans le presse-papier.');
      } catch (error) {
        announce(
          'Impossible de copier le lien. Copiez l’adresse depuis la barre du navigateur.',
          true,
        );
      }
    });
  });
});
