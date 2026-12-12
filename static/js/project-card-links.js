(() => {
    // Keep decorative image-banner links out of focus on pointer press so
    // document.activeElement never lands inside an aria-hidden="true" anchor,
    // while keeping native click, modified-click, middle-click, and image context menus.
    document.addEventListener('mousedown', (event) => {
        if (event.target instanceof Element && event.target.closest('a[data-card-banner-link]')) {
            event.preventDefault();
        }
    });

    document.addEventListener('focusin', (event) => {
        const link = event.target instanceof Element
            ? event.target.closest('a[data-card-banner-link]')
            : null;
        if (link) {
            link.blur();
        }
    });
})();
