# UI-review mode: visual and accessibility review

`dt` is the platform's device tool: `adt` on Android, `idt` on iOS.

Goal: a picky, evidence-backed review of how the screens look and how accessible they are.
Choose the screens with the user (or from the charter); go through each one the same way.

## Per screen

1. `dt observe --name <screen> --bounds --full` (positions and sizes for the target checks) and look at the full-size screenshot, not only the preview.
2. Accessibility (from the element tree):
   - Touch targets at least 48x48 dp on Android (dp = px * 160 / dpi, density from `adt info`), 44x44 pt on iOS (`idt` sizes are already in points).
   - Every control has a label; icons and image buttons have a content description (Android) or accessibility label (iOS); decorative images don't (a label read twice is a finding).
   - Checkboxes, switches and inputs are labelled by their own text or description, not only by a neighbouring text.
   - Controls are exposed as controls: on iOS a tappable image or text without the button trait shows up as `Image` or `StaticText`, not `Button`, and VoiceOver won't say it can be activated.
   - `sr-only` texts (Android): present where visible text is drawn as an image, and saying the same as what's shown.
   - Hidden controls still in the tree (behind other controls) are focusable traps for screen readers.
   - Contrast of text against its background at least 4.5:1 (3:1 for large text): `dt contrast` measures it, and sampling a screenshot crop checks it.
     "nothing measured" is not a pass, and on iOS it leaves out texts inside buttons and list rows: look at those yourself.
3. Visual (pixel-picky; Material 3 conventions on Android, Apple's Human Interface Guidelines on iOS):
   - Overlaps: cards or banners covering navigation, clipped text, content under system bars.
   - Alignment, spacing and typography consistent with the rest of the app.
   - Truncation and wrapping with real data; empty, loading and error states.
4. Content and localisation:
   - One language per screen, including image descriptions.
   - Number, decimal and date formats of the locale ("1,99" vs "3.75").
   - Consistent tone (formal vs informal) and copy that matches the controls it refers to.
   - Terms used the way `about.glossary` defines them, and the same term for the same thing everywhere.

Crop evidence to the problem area and keep the full screenshot next to it.

## Config stress (emulator or simulator, or a phone only with approval)

Font size largest (Dynamic Type on iOS), display size largest (Android), Increase Contrast (iOS), dark mode, landscape, right-to-left layout.
- Android: `adt env --font-scale 2.0 --display-size largest --dark on --orientation landscape`, and `adt env --rtl on --package PKG` (Android 13 or later).
- iOS: `idt env --text-size accessibility-extra-extra-extra-large --increase-contrast on --dark on`, `idt rotate landscape`, and `idt env --rtl on`, then `idt app launch BUNDLE` again: only an app that `idt` starts is mirrored.

They record the original settings, and `env --reset` or `session end` restores them.
Check one change at a time first, then the largest text together with the largest display size: that is where text gets cut off.
Right-to-left: look at the screenshot to see that the layout really turned before you judge it. Texts stay in the app's language; back arrows, progress bars and swipes should be mirrored, while logos, media controls and phone numbers should not.
On a test device or emulator they need no approval; on a personal phone each is listed in the plan, and Go approves them (`--approval "session plan: ..."`).

## Screen sizes

A layout that is right on one phone can break on the next. When the app profile lists `target_devices`, check those; otherwise say which sizes you checked and put the rest in `not_covered`.
- **Android:** `adt info` prints the layout width in dp and its class: compact (under 600 dp), medium (600 to 839 dp), expanded (840 dp and up).
  Good coverage is a small phone (about 360 dp), a common one (about 411 dp) and a tablet, each on an emulator of its own. `--display-size largest` makes a phone narrower still.
- **iPhone:** the smallest and the largest one the app supports.

For an app that supports iPad, Android tablets or folding phones, also check:
- The smallest and the largest iPad, each in portrait and landscape.
- A narrow window (iPad window or Split View, Android split screen), and changing its size while a form is half filled in.
- Nothing is just a stretched phone screen: buttons and text lines as wide as the whole tablet, one column with empty space beside it, a picture blown up until it blurs.
- Folding and unfolding with unsaved input: typed text, the selection, the scroll position and open dialogs must survive, and nothing important may sit on the fold.
- An iPhone-only app on an iPad: it runs in a phone-sized window, and every screen must still be usable there.
- iPad extras, when the app claims them: several windows (Stage Manager), the menu bar, keyboard shortcuts and a pointer.

`idt` works in an iPad window and on a folding iPhone; what to watch for is under "Windows and folding iPhones" in the `ios-device` skill.

## Screen reader (optional)

TalkBack on Android, VoiceOver on iOS: only on an emulator or simulator, or with the user's approval (it changes how the device behaves).
Check focus order and what is announced for the main journey.
Without running it, say in the finding that it was judged from the element tree only.
