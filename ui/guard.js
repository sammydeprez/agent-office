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
