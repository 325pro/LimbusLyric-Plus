无限歌词 · 网页听歌伴侣 1.0.0

打开桌面端的 SPlayer 桥接页，勾选「启用网页听歌本地桥接」。默认端口为 14569。
首页可选「网页听歌伴侣」仅跟随网页，也可用通用模式自动切换播放器。

以下两种方式任选一种，避免同一首歌重复上报。

一、油猴脚本
安装 Tampermonkey、Violentmonkey、ScriptCat、Greasemonkey 4 或 Safari Userscripts。将 wuxian-web-bridge.user.js 导入脚本管理器，
也可新建脚本并粘贴文件全部内容后保存。允许脚本访问本机 127.0.0.1，刷新音乐页。
自定义端口请在脚本菜单中选择「设置无限歌词本地端口」，并刷新其他已打开的音乐页。

二、浏览器扩展
Chrome 打开 chrome://extensions，Edge 打开 edge://extensions，打开「开发者模式」。
选择「加载已解压的扩展程序」，选中含有 manifest.json 的 browser-extension 文件夹。
从桌面端导出时，该目录名为 WuxianLyric-WebExtension。加载后保留此目录，刷新音乐页。
Firefox 用户：先将导出目录中的 manifest.firefox.json 复制覆盖为 manifest.json，
再在 about:debugging 的「此 Firefox」中临时加载该 manifest.json 即可。
点击扩展图标可查看桌面连接、开关当前标签页或设置与桌面端相同的端口。

三、网页联动与接管
音乐网站默认联动，新增汽水音乐、咪咕音乐、千千音乐、B 站音频区、Bandcamp、Deezer 和 TIDAL。
B 站、YouTube 首页待机，站内进入视频页无需刷新。视频和抖音默认关闭，点右下角「🎵 无限歌词」开关。
在 Navidrome、Jellyfin、Emby、SPlayer Web 等其他 HTTP/HTTPS 网页，点击扩展图标 →「接管当前网页」。
仅对当前页面注入，播放后自动同步，可在弹窗关闭。刷新后需重新接管，浏览器受限页面除外。
桌面端离线时伴侣会自动重试。
伴侣向本机发送曲目信息、站点、页面路径、封面地址及进度，不传输音视频内容。
