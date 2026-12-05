"""Resizable columns: pointer moves stay in the browser; save only on release."""

import json
from nicegui import ui


def resize_handle(ctx, variable, value, minimum, maximum, label, *, direction=1, percent=False):
    handle = ui.element("div").classes("resize-handle").props(
        f'role="separator" tabindex="0" aria-orientation="vertical" aria-label="{label}" '
        f'aria-valuemin="{minimum}" aria-valuemax="{maximum}" aria-valuenow="{value}"'
    )
    configuration = json.dumps(dict(variable=variable, minimum=minimum, maximum=maximum,
                                    direction=direction, percent=percent))
    handler = """(event) => {
        const cfg = CONFIG;
        const h = event.currentTarget, parent = h.parentElement;
        const unit = cfg.percent ? '%' : 'px';
        const initial = parseFloat(getComputedStyle(parent).getPropertyValue('--' + cfg.variable));
        let current = initial;
        const set = (v) => {
            let max = cfg.maximum;
            if (!cfg.percent && parent.classList.contains('model-layout')) {
                const other = cfg.variable === 'object-width'
                    ? parseFloat(getComputedStyle(parent).getPropertyValue('--agent-width')) || 0
                    : parseFloat(getComputedStyle(parent).getPropertyValue('--object-width')) || 0;
                max = Math.min(max, parent.clientWidth - other - 300 - 14);
            }
            current = Math.max(cfg.minimum, Math.min(max, v));
            parent.style.setProperty('--' + cfg.variable, current + unit);
            h.setAttribute('aria-valuenow', Math.round(current));
        };
        if (event.type === 'keydown') {
            if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
            event.preventDefault();
            const step = cfg.percent ? 2 : 16;
            set(event.key === 'Home' ? cfg.minimum : event.key === 'End' ? cfg.maximum :
                initial + (event.key === 'ArrowRight' ? 1 : -1) * cfg.direction * step);
            emit({value: current});
            return;
        }
        event.preventDefault();
        const start = event.clientX;
        h.setPointerCapture(event.pointerId);
        h.classList.add('resizing');
        const move = e => set(initial + (e.clientX - start) * cfg.direction *
                              (cfg.percent ? 100 / parent.clientWidth : 1));
        const cleanup = () => {
            h.removeEventListener('pointermove', move);
            h.removeEventListener('pointerup', finish);
            h.removeEventListener('pointercancel', cancel);
            h.classList.remove('resizing');
        };
        const finish = () => {cleanup(); window.dispatchEvent(new Event('resize')); emit({value: current});};
        const cancel = () => {set(initial); cleanup();};
        h.addEventListener('pointermove', move);
        h.addEventListener('pointerup', finish, {once:true});
        h.addEventListener('pointercancel', cancel, {once:true});
    }""".replace("CONFIG", configuration)

    def save(event):
        selected = round(max(minimum, min(maximum, float(event.args["value"]))), 1)
        ctx.state.layout[variable] = selected
        ctx.services.save_preferences({"layout": ctx.state.layout})
        handle.props(f'aria-valuenow="{selected}"')

    handle.on("pointerdown", save, js_handler=handler)
    handle.on("keydown", save, js_handler=handler)
    return handle
