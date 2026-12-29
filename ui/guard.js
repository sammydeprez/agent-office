// The page sometimes moves on by itself: after an action the next item slides in under the pointer, and a second
// click would act on what nobody has read. This says what has to wait, and for how long.

export function guard(now = () => Date.now()) {
  let at = -Infinity, unread = false, elsewhere = false;
  const quiet = (ms = 1000) => now() - at < ms;
  return {
    // the page moved on, and what stands there now was not chosen. fromElsewhere: opened by a button of another view
    moved(fromElsewhere = false) { at = now(); unread = true; elsewhere = fromElsewhere; },
    chose() { unread = false; },                       // a row, an arrow or Enter: you picked what is shown
    quiet,
    // a button that sends or saves: a second on what you did not choose, and on a phone 0.4 s against a double tap
    locked: phone => (unread && quiet()) || (phone && quiet(400)),
    // a row of the list only opens something, so it waits for the double tap alone; all of it after another view
    rows: phone => quiet(elsewhere ? 1000 : phone ? 400 : 0),
  };
}

// buttons that are held back look like it: the box is dimmed for as long as they wait
export function dimmer(box) {
  let lifted = 0;
  return (ms = 1000) => {
    box.classList.add("held");
    clearTimeout(lifted);
    lifted = setTimeout(() => box.classList.remove("held"), ms);
  };
}

/* A click that jumps: to another view, or to another place on the page. Whatever lies under the pointer then was not
   chosen, and a double click has a second half on its way. So for a second nothing on the page gets a click, buttons
   and rows alike: the window hears it first. box: dimmed meanwhile. Returns hold(). */
export function shield(window, box, now = () => Date.now()) {
  let until = -Infinity;
  const dim = dimmer(box);
  const stop = e => { if (now() < until) { e.preventDefault(); e.stopImmediatePropagation(); } };
  for (const type of ["click", "mousedown", "pointerdown", "pointerup", "touchend"]) window.addEventListener(type, stop, { capture: true, passive: false });
  return (ms = 1000) => {
    until = now() + ms;
    dim(ms);
  };
}
