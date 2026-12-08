// Managed by Stackhull: edit `user`; the `cs` block is rewritten on link sync.
const user = {};
const cs = { /* BEGIN CS MANAGED */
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
/* END CS MANAGED */ };
module.exports = { ...user, ...cs,
  torznab: [...(user.torznab ?? []), ...cs.torznab],
  sonarr: [...(user.sonarr ?? []), ...cs.sonarr],
  radarr: [...(user.radarr ?? []), ...cs.radarr] };
