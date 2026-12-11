# SPYTube tester brief

App: SPYTube (com.spytube.app), a streaming client for movies, series, anime,
and live TV. No account or sign-up. Hindi audio is the default.

What to check, in order:

1. First launch: splash, home loads with posters, no crash, no stuck spinner.
2. Home: scroll rails, open a title, detail page shows episodes or movie info.
3. Playback: Play starts video, controls appear on tap, seek bar moves,
   Next Episode advances on series, back returns cleanly.
4. Search: type a query, results appear, open a result.
5. Tabs: Movies, Live TV, Downloads, My List each render real content or an
   honest empty state.
6. Layout: nothing clipped, wrapped mid-word, or hidden under system bars at
   this persona's screen size, font scale, and locale. Text stays inside its
   buttons and cards.

Out of scope: actual stream quality, server availability, account flows
(there are none), purchases (there are none).

Every step: screenshot first, then act. Findings name the persona, the step,
and the screenshot that shows the problem.
