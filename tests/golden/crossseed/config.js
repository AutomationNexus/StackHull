// Managed by Stackhull: edit `user`; the `hull` block is rewritten on link sync.
const user = {};
const hull = { /* BEGIN HULL MANAGED */
  "action": "save",
  "apiKey": "<api_key>",
  "dataDirs": [],
  "linkDirs": [],
  "linkType": "hardlink",
  "outputDir": "/cross-seeds",
  "radarr": [],
  "sonarr": [],
  "torrentClients": [],
  "torrentDir": "/torrents",
  "torznab": [],
  "useClientTorrents": false
/* END HULL MANAGED */ };
module.exports = { ...user, ...hull,
  torznab: [...(user.torznab ?? []), ...hull.torznab],
  sonarr: [...(user.sonarr ?? []), ...hull.sonarr],
  radarr: [...(user.radarr ?? []), ...hull.radarr] };
