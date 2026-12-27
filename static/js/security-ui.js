'use strict';
// Fixed declarative behaviors; never evaluate HTML attributes as code.
document.addEventListener('submit', event => {
    const message = event.target?.dataset?.confirmSubmit;
    if (message && !window.confirm(message)) event.preventDefault();
});
document.addEventListener('click', event => {
    const target = event.target.closest('[data-confirm-click],[data-print-page]');
    if (!target) return;
    if (target.dataset.confirmClick && !window.confirm(target.dataset.confirmClick)) {
        event.preventDefault(); event.stopPropagation(); return;
    }
    if (target.hasAttribute('data-print-page')) {event.preventDefault();window.print();}
});
document.addEventListener('change', event => {
    if (event.target.matches('[data-auto-submit]') && event.target.form)
        event.target.form.requestSubmit();
});
