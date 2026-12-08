(() => {
    const button = document.getElementById('interests-menu-button');
    const panel = document.getElementById('interests-menu');
    const menu = button.parentElement;
    let openedByActivation = false;

    function setExpanded(expanded) {
        panel.hidden = !expanded;
        button.setAttribute('aria-expanded', String(expanded));
        if (!expanded) openedByActivation = false;
    }

    button.addEventListener('click', (event) => {
        // A pointer click can keep a hover-open panel open after the pointer leaves.
        openedByActivation = panel.hidden || (!openedByActivation && event.detail > 0);
        setExpanded(openedByActivation);
    });

    menu.addEventListener('pointerenter', (event) => {
        if (event.pointerType === 'mouse') setExpanded(true);
    });

    menu.addEventListener('pointerleave', (event) => {
        if (event.pointerType === 'mouse' && !openedByActivation && !panel.contains(document.activeElement)) {
            setExpanded(false);
        }
    });

    menu.addEventListener('focusout', (event) => {
        if (!menu.contains(event.relatedTarget)) setExpanded(false);
    });

    document.addEventListener('click', (event) => {
        if (!panel.hidden && !menu.contains(event.target)) setExpanded(false);
    });

    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || panel.hidden) return;

        if (menu.contains(document.activeElement)) {
            event.preventDefault();
            button.focus();
        }
        setExpanded(false);
    });
})();
