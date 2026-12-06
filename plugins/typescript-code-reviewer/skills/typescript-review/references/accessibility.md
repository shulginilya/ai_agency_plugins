# Accessibility

Load this in the **react** pass, after [react.md](react.md). It covers what a
diff can show: whether someone using a keyboard or a screen reader can still
use what the change adds. It is not a full accessibility audit.

The checks follow [WCAG 2.2](https://www.w3.org/TR/WCAG22/) and the
[WAI-ARIA Authoring Practices](https://www.w3.org/WAI/ARIA/apg/) from W3C,
written here in our own words, so the failure each one names is this plugin's
reading. Follow a check's link for the source's reasoning.

## How a practice becomes a finding

Name who is stopped and doing what: "a keyboard user cannot open the filter
menu, so cannot filter orders". Severity on the review's scale (`SKILL.md`,
section 5):

- **major**: a keyboard or screen reader user cannot complete a task the
  change adds or touches, or never learns that it failed.
- **minor**: they can complete it, with a real obstacle.

A component library that already does the job (Radix, React Aria, Headless UI,
MUI, a native `<dialog>` opened with `showModal()`) is not a finding unless the
change switches that behaviour off. Report what the diff adds or makes worse.

## Keyboard and focus

- **A control only a mouse can use.** `onClick` on a `div`, `span`, `li`, `tr` or `img`, or on an `a` with no `href`, that lacks any of a role, `tabIndex` and a key handler, or an action that appears only on hover. Failure: a keyboard user cannot reach or press it. Use a `button` or a link. An `a` with `href="#"` used as a button is reachable and works with Enter, so it is at most a **minor** (it is announced as a link and Space does nothing). A click target whose action the keyboard already reaches another way (a wrapper around a real button or link, a dialog backdrop beside Escape and a Close button) is not a finding. [Keyboard](https://www.w3.org/WAI/WCAG22/Understanding/keyboard.html)
- **A keyboard trap.** A key handler that calls `preventDefault()` on Tab, or a `blur` handler that puts focus back, with no key that leaves. Failure: once inside, a keyboard user cannot get to the rest of the page. A modal dialog that closes on Escape is not a trap. [No keyboard trap](https://www.w3.org/WAI/WCAG22/Understanding/no-keyboard-trap.html)
- **The focus indicator removed.** In a TypeScript or JavaScript file, an inline style or CSS-in-JS `outline: none` or `outline: 0`, or a class such as `outline-none` or `outline-hidden`, with no visible replacement on `:focus-visible` or `:focus`. Failure: a keyboard user cannot see which control Enter will press. A rule limited to `:focus:not(:focus-visible)` (mouse focus) or to elements with `tabindex="-1"` is not a finding. [Focus visible](https://www.w3.org/WAI/WCAG22/Understanding/focus-visible.html)
- **A modal dialog that does not hold focus.** A hand-made overlay where focus does not move inside on open, Tab reaches the page behind, Escape does not close it, or focus does not return on close. Failure: a keyboard user operates controls they cannot see, or is sent to the top of the page afterwards. [Dialog (modal) pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/)
- **A menu without its keyboard.** An element with `role="menu"`, or a custom action menu, where focus does not move into it on open, arrow keys do not move between items, or Escape does not close it and return focus; or its button has no `aria-expanded`. Failure: a screen reader announces a menu that does not answer the keys a menu answers. A show-and-hide list of ordinary links or buttons without menu roles is not a finding for arrow keys. [Menu pattern](https://www.w3.org/WAI/ARIA/apg/patterns/menubar/) [Menu button](https://www.w3.org/WAI/ARIA/apg/patterns/menu-button/)
- **Tabs without their keyboard.** `role="tablist"` and `role="tab"` with no arrow-key movement or no `aria-selected`. Failure: a screen reader user is told these are tabs and cannot move between them, or cannot tell which is open. Plain buttons that swap panels, with no tab roles, are not a finding. [Tabs pattern](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/)

- **A positive `tabIndex`.** `tabIndex={1}` or any value above 0 on an element. Failure: it jumps ahead of every other control in Tab order, so a keyboard user is sent through the page in an order that no longer follows what they see, and every control added later lands behind it. Use `tabIndex={0}` to make an element focusable in its place and `-1` to focus it from code; change the order in the markup. [MDN tabindex](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Global_attributes/tabindex) [Focus order](https://www.w3.org/WAI/WCAG22/Understanding/focus-order.html)
- **A show-and-hide button with no state.** A button that opens or closes a panel, an accordion section, a filter list or a navigation drawer without `aria-expanded` (kept in step with what shows). Failure: a screen reader user presses it and hears nothing change, so cannot tell whether the content is open. A native `<details>`, a menu already covered by the menu check, a button that opens a modal dialog and moves focus into it (the dialog check covers it), and a library accordion that sets it are not findings. [Disclosure pattern](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/)
- **A time limit the user cannot extend.** A `setTimeout` or timer in the code that logs the user out, closes a dialog, redirects, or removes a message that holds an error or the only way to undo, with no warning of at least 20 seconds and simple way to extend it, and no setting that turns the limit off or lengthens it at least tenfold. Failure: someone who reads, types or moves slowly loses their work or the message before they can act, and cannot get it back. Rate it **major** when work is lost or an error disappears before it can be read, otherwise a **minor**. A timer longer than 20 hours, a real-time event (an auction), one that is essential, and a toast that only confirms something visible elsewhere are not findings. [Timing adjustable](https://www.w3.org/WAI/WCAG22/Understanding/timing-adjustable.html)
- **An action only a drag can do.** Reordering, resizing, a slider or a drop zone that works only by dragging. Failure: someone who cannot hold and move a pointer, or uses a keyboard, cannot do it; name the action. Add buttons or a menu that do the same. A drag library with its keyboard sensor on covers the keyboard, not the single click. [Dragging movements](https://www.w3.org/WAI/WCAG22/Understanding/dragging-movements.html)
- **Paste blocked where a secret is typed.** `preventDefault()` on `paste` or `drop` on a password or one-time code field. Failure: the user must retype from memory or another screen, and may not be able to sign in. [Accessible authentication](https://www.w3.org/WAI/WCAG22/Understanding/accessible-authentication-minimum.html)
- **Zoom switched off.** A viewport meta tag or Next.js `viewport` export with `user-scalable=no`, `userScalable: false` or a maximum scale below 2. Failure: a low-vision user on a phone cannot enlarge the page where the browser obeys it. [Resize text](https://www.w3.org/WAI/WCAG22/Understanding/resize-text.html)
- **Focus lost on a client-side navigation.** A hand-made router or a view swap that removes the focused element and neither moves focus nor announces the new view. Failure: a screen reader user hears nothing, and a keyboard user starts again from the top. Next.js announces its own route changes, and a router that manages focus is not a finding. [Focus order](https://www.w3.org/WAI/WCAG22/Understanding/focus-order.html)
- **Content that moves on its own.** A carousel, ticker or auto-playing animation or video driven by the code, that starts by itself, lasts over five seconds beside other content and has no pause or stop. Failure: a user who is distracted by motion, or reads slowly, cannot read the page. A loading indicator is not a finding. [Pause, stop, hide](https://www.w3.org/WAI/WCAG22/Understanding/pause-stop-hide.html)

## Names and alternatives

- **A control with no name.** An icon-only button or link with no text, `aria-label`, `aria-labelledby` or `title`, or an input with no label (`for` or a wrapping `<label>`), `aria-label`, `aria-labelledby`, `title` or placeholder. Failure: a screen reader says only "button" or "edit text", so the user cannot tell what it does. An input named only by its placeholder is a **minor**: the hint disappears once the user types. [Name, role, value](https://www.w3.org/WAI/WCAG22/Understanding/name-role-value.html)
- **An image with no text alternative.** An `img` or icon that carries information with no `alt` or accessible name. Failure: say what the user never learns, such as the status an icon alone shows. A decorative image with `alt=""` is correct. [Non-text content](https://www.w3.org/WAI/WCAG22/Understanding/non-text-content.html)
- **A hard-coded `id` in a component rendered more than once.** A reusable component (a form field, a list row) that sets `id="email"` and pairs it with `htmlFor="email"`, `aria-describedby` or `aria-labelledby`. Failure: rendered twice, the page has two of the same id, so the second label names the first input and a screen reader reads the wrong name or hint; clicking the second label focuses the first field. Generate it with `useId`. An id in a component that is rendered once is not a finding. [useId](https://react.dev/reference/react/useId) [Info and relationships](https://www.w3.org/WAI/WCAG22/Understanding/info-and-relationships.html)
- **An `iframe` with no `title`.** An embedded video, map, form or widget with no `title` (or `aria-label`). Failure: a screen reader lists "frame" and the user cannot tell what it holds without entering it. A hidden frame (`aria-hidden`, `display: none`, a tracking or messaging frame no one reads) is not a finding. [Technique H64](https://www.w3.org/WAI/WCAG22/Techniques/html/H64) [Name, role, value](https://www.w3.org/WAI/WCAG22/Understanding/name-role-value.html)
- **A name on an element that cannot have one.** `aria-label` or `aria-labelledby` on a `div`, `span` or `p` with no `role`, or on a role that does not take a name, and `aria-labelledby`, `aria-describedby` or `aria-controls` that points at an id rendered nowhere in the component. Failure: the screen reader ignores the label or finds nothing to read, so the control stays unnamed. Add a role that takes a name (`group`, `region`, `img`), or put the name on a real control. A target that is rendered in another file is not a finding until you have searched for it. [WAI-ARIA 1.2](https://www.w3.org/TR/wai-aria-1.2/#namefromprohibited)
- **Focusable content hidden from screen readers.** `aria-hidden="true"` on an element that is, or contains, something focusable and visible. Failure: Tab lands on a control the screen reader does not announce. [aria-hidden](https://www.w3.org/TR/wai-aria-1.2/#aria-hidden)

- **A field about the user with no `autocomplete`.** A name, email, phone, address or sign-in field without the matching token (`email`, `username`, `current-password`). Failure: someone who relies on autofill must type it all; a **minor**. A field about another person is not a finding. [Identify input purpose](https://www.w3.org/WAI/WCAG22/Understanding/identify-input-purpose.html)
- **Structure shown only by layout.** Radio buttons or checkboxes that answer one question with no `fieldset` and `legend`, labelled `role="group"` or labelled `role="radiogroup"`; a data table built from `div`s with no table, row and column-header roles, or a `<table>` with no `th`. Failure: a screen reader reads "Yes", "No" or a cell value without the question or column it belongs to. [Info and relationships](https://www.w3.org/WAI/WCAG22/Understanding/info-and-relationships.html)
- **Video with speech and no captions.** A `video` or player with recorded speech and no captions track or caption option. Failure: a deaf user gets none of what is said. A muted decorative loop is not a finding, and when the file's content is unknown, say so instead of assuming. [Captions](https://www.w3.org/WAI/WCAG22/Understanding/captions-prerecorded.html)

- **A new Next.js page with no title.** A new `page` in the App Router with no `metadata` or `generateMetadata` that sets `title`, and no layout specific to its route that sets one. Failure: the page inherits the site-wide title (or has none), so the browser tab and the screen reader's page announcement are the same on every page and a user with several tabs open cannot tell which page this is; a **minor**. A layout for this section that sets its own `title`, a `<title>` the page renders itself (React 19 hoists it), and a `title.template` with a title set below it are not findings; `title.template` alone does nothing without a title. A Pages Router page with `<Head><title>` is not a finding. [Page titled](https://www.w3.org/WAI/WCAG22/Understanding/page-titled.html) [Next.js metadata](https://nextjs.org/docs/app/api-reference/functions/generate-metadata)

## What gets announced

- **A status nobody hears.** A result, "saved", a count of matches, a loading or error message that appears without moving focus and has no `role="status"`, `role="alert"` or `aria-live`. A `status` or `aria-live="polite"` region that is mounted together with its text may stay silent, so it must be there before the text arrives. Failure: a screen reader user submits and hears nothing. [Status messages](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html)
- **A form error that is only visual.** An invalid field marked by colour or by text not tied to it (`aria-describedby`, `aria-invalid`), with focus left on the submit button. Failure: a screen reader user cannot tell which field is wrong or why, so cannot submit. Error text that names the field and is in a live region or receives focus is not a finding. [Error identification](https://www.w3.org/WAI/WCAG22/Understanding/error-identification.html)

## Not findings

These need a rendered page or the whole application, so a diff cannot prove
them: colour contrast, how text and layout reflow at zoom, heading order,
landmarks and page language, target size, reading order, and motion
preferences. Never report them here; a design or accessibility review of the
running page covers them.

Stylesheets are not reviewed: never open one or report what it contains.
