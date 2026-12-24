/* The saved look, set before the first paint so no page flashes another one. A file of its own because the panel's
   content security policy allows no inline script. It mirrors src/components/shell/storage.ts (same keys, same
   defaults), which takes over once the app runs. An unknown palette name has no CSS and shows the default. */
(function () {
  var root = document.documentElement
  function read(key) { try { return localStorage.getItem(key) } catch (e) { return null } }
  var mode = read('hull.theme')
  if (mode === 'device') {
    try { mode = matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark' } catch (e) { mode = 'dark' }
  }
  root.dataset.theme = mode === 'light' ? 'light' : 'dark'
  root.dataset.pal = read('hull.palette') || 'skyway'
  if (read('hull.motion') === 'calm') root.classList.add('calm')
})()
