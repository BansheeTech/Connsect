# Notices

Connsect is released under the [MIT License](LICENSE). The web UI that `npm run build` produces, and
that the hub serves from `src/connsect/web`, also bundles the components below under their own
licenses.

## Prism Window Manager: linking exception

`@prism-wm/core`, `@prism-wm/vue` and `@prism-wm/styles`
([BansheeTech/prism-wm](https://github.com/BansheeTech/prism-wm)) are
Copyright © 2023-2026 Banshee Technologies S.L. and licensed under the GNU Affero General Public
License, version 3 or later. **Prism stays under that license, inside Connsect too.**

As copyright holder, Banshee Technologies S.L. grants the following additional permission under
section 7 of the GNU Affero General Public License, version 3:

> **1. Library use in Connsect.** If you combine Connsect, or a modified version of Connsect, with
> Prism Window Manager, and you use Prism only as a library, through its published packages
> (`@prism-wm/core`, `@prism-wm/vue`, `@prism-wm/styles`) and without modifying it, you may convey and
> serve the combination, and the code in it that is not Prism may be licensed under the MIT License,
> without the GNU Affero General Public License applying to that code.
>
> **2. Unmodified Prism only.** This permission does not cover modified versions of Prism Window
> Manager. If you modify Prism, or copy its source code into another work instead of using it as a
> library, this permission does not apply to that work, which is then covered as a whole by the GNU
> Affero General Public License.
>
> **3. Prism's license does not change.** Prism Window Manager, every copy of it and every part of it
> remain under the GNU Affero General Public License, version 3 or later. This permission grants no
> right to use or distribute Prism, or any part of it, under the MIT License or any other terms, and
> grants nothing for using Prism outside Connsect.

In practice:

| You…                                          | Then                                                                         |
| --------------------------------------------- | ---------------------------------------------------------------------------- |
| fork Connsect and change its code             | Fine, under MIT.                                                             |
| keep Prism as an unmodified dependency        | Fine: your fork stays MIT, Prism stays AGPL.                                 |
| remove Prism from your fork                   | Fine, under MIT.                                                             |
| modify Prism, or copy its code into your work | The permission does not apply: your whole work is AGPL.                      |
| take Prism out of Connsect to use elsewhere   | It is AGPL. A commercial license is available from Banshee Technologies S.L. |

## Other bundled components

| Component                                                                                      | License                   |
| ---------------------------------------------------------------------------------------------- | ------------------------- |
| [Vue](https://github.com/vuejs/core)                                                           | MIT                       |
| [Recursive](https://github.com/arrowtype/recursive) font, via `@fontsource-variable/recursive` | SIL Open Font License 1.1 |

The hub itself bundles four static cuts of [Recursive](https://github.com/arrowtype/recursive) 1.085
in `src/connsect/fonts` for PDF exports, under the SIL Open Font License 1.1 (`OFL.txt` beside them),
and builds those PDFs with [ReportLab](https://www.reportlab.com/) (BSD license), installed as a
dependency.
