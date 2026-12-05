document.addEventListener('DOMContentLoaded', () => {
  const menu = document.querySelector('[data-navigation-menu]');
  const toggle = menu
    ? menu.querySelector('[data-navigation-menu-toggle]')
    : null;

  if (!menu || !toggle) {
    return;
  }

  const updateToggleLabel = () => {
    toggle.setAttribute(
      'aria-label',
      menu.open ? 'Fermer le menu de navigation' : 'Ouvrir le menu de navigation',
    );
  };

  menu.addEventListener('toggle', updateToggleLabel);
  updateToggleLabel();

  document.addEventListener('click', (event) => {
    if (menu.open && !menu.contains(event.target)) {
      menu.open = false;
    }

    if (
      menu.open &&
      event.target instanceof Element &&
      event.target.closest('.fj-menu__link')
    ) {
      menu.open = false;
    }
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && menu.open) {
      menu.open = false;
      toggle.focus();
    }
  });
});
