// ============================================================================
// ATK-MC5640 (OV5640) x ESP32-S3-N16R8 取像固件
//
// 启动顺序（每一步都有串口回显，失败即停在那一步，不会静默）：
//   1. 打印芯片 / PSRAM 信息
//   2. SCCB 总线扫描 + 读 chip ID（期望 0x5640）
//   3. 初始化摄像头（DVP 8 位 + JPEG）
//   4. 起 softAP，浏览器看流
//
// 串口命令（115200，行尾回车）：
//   ?        帮助
//   i        重新扫描 SCCB 并读 chip ID
//   j        抓一帧，打印字节数
//   f0..f6   切分辨率（见 kFs 表）
//   q0..q63  JPEG 质量，数字越小越清晰
//   r        重新初始化摄像头（换了线之后不必重新烧录）
// ============================================================================

#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <ESPmDNS.h>
#include "esp_camera.h"
#include "pins.h"

#define AP_SSID   "OV5640-TEST"
#define AP_PASS   "12345678"
#define SCCB_ADDR 0x3C

// ---------------------------------------------------------------------------
// 双口输出：板子有两个 Type-C
//   Serial  = 原生 USB（USB-Serial-JTAG / CDC），VID 303A:1001
//   Serial0 = UART0，经 CH340/CP210x 桥接，VID 1A86/10C4
// 两个口同时打印，插哪个都能看；命令从两个口都能输入。
// ---------------------------------------------------------------------------
#define LOGF(...) do { Serial.printf(__VA_ARGS__); Serial0.printf(__VA_ARGS__); } while (0)
#define LOGS(x)   do { Serial.println(x);           Serial0.println(x); } while (0)

// ---------------------------------------------------------------------------
// 分辨率档位表
// ---------------------------------------------------------------------------
struct FsEntry {
  framesize_t fs;
  const char *name;
};
static const FsEntry kFs[] = {
  {FRAMESIZE_QVGA,  "320x240"},
  {FRAMESIZE_VGA,   "640x480"},
  {FRAMESIZE_SVGA,  "800x600"},
  {FRAMESIZE_XGA,   "1024x768"},
  {FRAMESIZE_HD,    "1280x720"},
  {FRAMESIZE_FHD,   "1920x1080"},
  {FRAMESIZE_QSXGA, "2592x1944"},
};
static const int kFsCount = (int)(sizeof(kFs) / sizeof(kFs[0]));

static WebServer server(80);
static Preferences prefs;
static bool     camOK      = false;
static uint8_t  gFsIdx     = 1;      // 默认 VGA
static uint8_t  gQuality   = 12;
static uint32_t gFrameCnt  = 0;
static uint32_t gFps       = 0;
static uint32_t gStatMs    = 0;
static size_t   gLastLen   = 0;

// 分辨率与单帧质量存 NVS，重启后保持上次的选择
static void saveCamCfg() {
  prefs.begin("cam", false);
  prefs.putUChar("fs", gFsIdx);
  prefs.putUChar("q", gQuality);
  prefs.end();
}
static void loadCamCfg() {
  prefs.begin("cam", true);
  uint8_t fs = prefs.getUChar("fs", 255);
  uint8_t q  = prefs.getUChar("q", 255);
  prefs.end();
  if (fs < kFsCount) gFsIdx = fs;
  if (q <= 63) gQuality = q;
}

// ---------------------------------------------------------------------------
// SCCB：16 位寄存器地址
// ---------------------------------------------------------------------------
static bool sccbRead(uint16_t reg, uint8_t &val) {
  Wire.beginTransmission(SCCB_ADDR);
  Wire.write((uint8_t)(reg >> 8));
  Wire.write((uint8_t)(reg & 0xFF));
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)SCCB_ADDR, 1) != 1) return false;
  val = (uint8_t)Wire.read();
  return true;
}

static void sccbScan() {
  int found = 0;
  for (uint8_t a = 0x08; a < 0x78; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      LOGF("  [i2c] 发现设备 0x%02X\n", a);
      found++;
    }
  }
  if (!found) LOGS("  [i2c] 总线上没有任何设备应答");
}

// 返回 true 表示读到期望的 0x5640
static bool probeChip(bool verbose) {
  Wire.begin(PIN_SCCB_SDA, PIN_SCCB_SCL, 100000);
  delay(20);

  if (verbose) {
    LOGS("[2] SCCB 扫描");
    sccbScan();
  }

  uint8_t hi = 0, lo = 0;
  bool ok1 = sccbRead(0x300A, hi);
  bool ok2 = sccbRead(0x300B, lo);
  if (!ok1 || !ok2) {
    LOGS("  [sccb] 读 0x300A/0x300B 无应答 -> 芯片未上电 / 上拉缺失 / SDA SCL 接反");
    return false;
  }

  LOGF("  chip id = 0x%02X%02X（期望 0x5640）\n", hi, lo);
  if (hi != 0x56 || lo != 0x40) {
    LOGS("  [sccb] 有应答但 ID 不符 -> 不是 OV5640，或数据线/D0-D7 之外有误");
    return false;
  }
  LOGS("  [sccb] OK");
  return true;
}

// ---------------------------------------------------------------------------
// 摄像头
// ---------------------------------------------------------------------------
static bool camInit() {
  camera_config_t cfg = {};
  cfg.pin_pwdn     = PIN_PWDN;
  cfg.pin_reset    = PIN_RESET;
  cfg.pin_xclk     = PIN_XCLK;
  cfg.pin_sccb_sda = PIN_SCCB_SDA;
  cfg.pin_sccb_scl = PIN_SCCB_SCL;
  cfg.pin_d0 = PIN_D0;  cfg.pin_d1 = PIN_D1;
  cfg.pin_d2 = PIN_D2;  cfg.pin_d3 = PIN_D3;
  cfg.pin_d4 = PIN_D4;  cfg.pin_d5 = PIN_D5;
  cfg.pin_d6 = PIN_D6;  cfg.pin_d7 = PIN_D7;
  cfg.pin_pclk  = PIN_PCLK;
  cfg.pin_vsync = PIN_VSYNC;
  cfg.pin_href  = PIN_HREF;

  cfg.xclk_freq_hz  = 20000000;
  cfg.ledc_timer    = LEDC_TIMER_0;
  cfg.ledc_channel  = LEDC_CHANNEL_0;
  cfg.pixel_format  = PIXFORMAT_JPEG;
  cfg.frame_size    = kFs[gFsIdx].fs;
  cfg.jpeg_quality  = gQuality;
  cfg.fb_count      = 2;
  cfg.fb_location   = CAMERA_FB_IN_PSRAM;
  cfg.grab_mode     = CAMERA_GRAB_LATEST;
  cfg.sccb_i2c_port = -1;

  esp_err_t err = esp_camera_init(&cfg);
  if (err != ESP_OK) {
    LOGF("  [cam] esp_camera_init 失败，错误码 0x%X\n", err);
    LOGS("        ESP_ERR_NOT_FOUND(0x105) = 传感器无应答");
    LOGS("        ESP_ERR_NO_MEM(0x101)    = 帧缓存分配失败，PSRAM 没开？");
    LOGS("        ESP_ERR_INVALID_STATE    = 引脚冲突");
    return false;
  }

  sensor_t *s = esp_camera_sensor_get();
  if (s) {
    LOGF("  [cam] sensor PID=0x%04X\n", s->id.PID);
    // 实测本模块出图左右镜像（仪器外壳上的字是反的），默认翻转水平方向
    prefs.begin("cam", true);
    int hm = prefs.getInt("hmir", 1);
    int vf = prefs.getInt("vfl", 0);
    prefs.end();
    s->set_hmirror(s, hm);
    s->set_vflip(s, vf);
  }
  return true;
}

// ---------------------------------------------------------------------------
// 取帧
// ---------------------------------------------------------------------------
static camera_fb_t *grab() {
  camera_fb_t *fb = esp_camera_fb_get();
  if (fb) {
    gFrameCnt++;
    gLastLen = fb->len;
  }
  return fb;
}

// ---------------------------------------------------------------------------
// Web
// ---------------------------------------------------------------------------
static const char *kPage = R"RAW(<!DOCTYPE html><html><head><meta charset="utf-8">
<title>OV5640 @ ESP32-S3</title>
<style>body{font-family:system-ui,sans-serif;margin:16px;background:#111;color:#eee}
h3{margin:8px 0}button{margin:2px;padding:6px 10px;background:#2a2a2a;color:#eee;
border:1px solid #444;border-radius:6px;cursor:pointer}button:hover{background:#3a3a3a}
img{max-width:100%;border:1px solid #333;margin-top:12px}
a{color:#6cf}code{color:#9f9}</style></head><body>
<h3>OV5640 / ESP32-S3-N16R8</h3>
<div>分辨率：<span id="fs">-</span> &nbsp; 质量 q<span id="q">-</span>
&nbsp; 帧率：<span id="fps">-</span> fps &nbsp; 单帧：<span id="len">-</span> B</div>
<div id="btns"></div>
<div><img id="v" src="/stream"></div>
<p><a href="/jpg" target="_blank">单帧原图 /jpg</a>（右键另存） &nbsp;|&nbsp;
<a href="/status">/status</a></p>
<script>
const N=["320x240","640x480","800x600","1024x768","1280x720","1920x1080","2592x1944"];
const b=document.getElementById('btns'), v=document.getElementById('v');
N.forEach((n,i)=>{const x=document.createElement('button');
 x.textContent=i+" "+n; x.onclick=()=>setFs(i); b.appendChild(x);});
b.appendChild(document.createElement('br'));
[30,20,12,8,4].forEach(q=>{const x=document.createElement('button');
 x.textContent="q"+q; x.onclick=()=>setQ(q); b.appendChild(x);});
b.appendChild(document.createElement('br'));
const L=document.createElement('span'); L.textContent="流："; b.appendChild(L);
[30,22,16,10].forEach(q=>{const x=document.createElement('button');
 x.textContent="q"+q; x.onclick=()=>cmd('/set?sq='+q,400); b.appendChild(x);});
b.appendChild(document.createElement('span')).textContent=" ";
[8,12,20].forEach(f=>{const x=document.createElement('button');
 x.textContent=f+"fps"; x.onclick=()=>cmd('/set?fps='+f,400); b.appendChild(x);});
// 板子同一时刻只服务一路连接，推流时 HTTP 请求发不进去，
// 所以所有改参数的按钮都先断开流，改完再重连。
var st=false;
function stop(){ st=false; v.removeAttribute('src'); v.src='data:,'; }
function start(){ st=true; v.src='/stream?t='+Date.now(); }
function cmd(url,wait){ stop(); fetch(url).then(()=>setTimeout(start,wait)).catch(()=>setTimeout(start,wait)); }
function setFs(i){ cmd('/set?fs='+i,2200); }
function setQ(q){ cmd('/set?q='+q,400); }
function upd(){ if(st) return; fetch('/status').then(r=>r.json()).then(j=>{
 document.getElementById('fs').textContent=j.fs;
 document.getElementById('q').textContent=j.q;
 document.getElementById('fps').textContent=j.fps;
 document.getElementById('len').textContent=j.len;}).catch(()=>{});}
setInterval(upd,2000); upd();
window.addEventListener('load',()=>setTimeout(start,600));
</script></body></html>)RAW";

static void handleRoot() {
  server.send_P(200, "text/html", kPage);
}

static void handleStatus() {
  char buf[192];
  snprintf(buf, sizeof(buf),
           "{\"fs\":\"%s\",\"q\":%d,\"fps\":%lu,\"len\":%lu,\"ok\":%s}",
           kFs[gFsIdx].name, gQuality,
           (unsigned long)gFps, (unsigned long)gLastLen,
           camOK ? "true" : "false");
  server.send(200, "application/json", buf);
}

static void handleJpg() {
  if (!camOK) { server.send(503, "text/plain", "camera not initialized"); return; }
  camera_fb_t *fb = grab();
  if (!fb) { server.send(503, "text/plain", "grab timeout"); return; }
  server.sendHeader("Content-Disposition", "inline; filename=cam.jpg");
  server.send_P(200, "image/jpeg", (const char *)fb->buf, fb->len);
  esp_camera_fb_return(fb);
}

static int gPendingFs = -1;   // 待重建的分辨率档位；deinit/init 放到 loop 里做
static uint8_t  gStreamQ   = 22;   // 流专用 JPEG 质量（比单帧更钝，换流畅）
static uint16_t gStreamFps = 12;   // 流帧率上限

static void handleSet() {
  if (server.hasArg("fs")) {
    int i = server.arg("fs").toInt();
    if (i >= 0 && i < kFsCount && i != (int)gFsIdx) {
      gFsIdx = (uint8_t)i;
      saveCamCfg();
      // 重建帧缓存耗时约 1~2 s，不能在本请求里同步做，否则浏览器那边先超时
      gPendingFs = i;
      LOGF("[cmd] 分辨率 -> %s，稍后重建帧缓存…\n", kFs[i].name);
    }
  }
  if (server.hasArg("q")) {
    int q = server.arg("q").toInt();
    if (q >= 0 && q <= 63) {
      gQuality = (uint8_t)q;
      sensor_t *s = esp_camera_sensor_get();
      if (s) s->set_quality(s, q);
      saveCamCfg();
      LOGF("[cmd] 质量 -> %d\n", q);
    }
  }
  if (server.hasArg("sq")) {
    int q = server.arg("sq").toInt();
    if (q >= 0 && q <= 63) {
      gStreamQ = (uint8_t)q;
      LOGF("[cmd] 流质量 -> %d（下次开流生效）\n", q);
    }
  }
  if (server.hasArg("fps")) {
    int f = server.arg("fps").toInt();
    if (f >= 1 && f <= 30) {
      gStreamFps = (uint16_t)f;
      LOGF("[cmd] 流帧率上限 -> %d\n", f);
    }
  }
  server.send(200, "text/plain", "ok");
}

#define PART_BOUNDARY "frame1234567890"
static bool gStreamBusy = false;      // 同一时刻只服务一路流，第二路直接 503

static void handleStream() {
  if (!camOK) { server.send(503, "text/plain", "camera not initialized"); return; }
  if (gStreamBusy) {
    server.send(503, "text/plain", "another stream is running; close the other tab");
    LOGS("[stream] 拒绝第二路连接（同时只服务一路）");
    return;
  }
  WiFiClient client = server.client();
  gStreamBusy = true;
  client.setNoDelay(true);
  client.setTimeout(2);               // 写超时 2 s，避免客户端断掉后卡死在这里

  // 流用较钝的质量，单帧 /jpg 仍用 gQuality，保证存证据时清晰
  sensor_t *s0 = esp_camera_sensor_get();
  if (s0) s0->set_quality(s0, gStreamQ);

  client.print("HTTP/1.1 200 OK\r\n");
  client.print("Content-Type: multipart/x-mixed-replace; boundary=" PART_BOUNDARY "\r\n");
  client.print("Cache-Control: no-cache\r\n");
  client.print("Connection: keep-alive\r\n\r\n");

  uint32_t lastMs = 0, sent = 0, t0 = millis();
  while (client.connected()) {
    if (millis() - lastMs < 1000u / gStreamFps) { delay(1); continue; }
    lastMs = millis();
    camera_fb_t *fb = grab();
    if (!fb) { LOGS("[stream] 取帧超时，结束本连接"); break; }
    char hdr[96];
    int n = snprintf(hdr, sizeof(hdr),
                     "--" PART_BOUNDARY "\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n",
                     (unsigned)fb->len);
    bool ok = (client.write((const uint8_t *)hdr, n) == (size_t)n)
           && (client.write(fb->buf, fb->len) == fb->len)
           && (client.write((const uint8_t *)"\r\n", 2) == 2);
    esp_camera_fb_return(fb);
    if (!ok) { LOGS("[stream] 写失败/超时，结束本连接"); break; }
    sent++;
  }
  uint32_t dur = millis() - t0;
  LOGF("[stream] 结束：%u 帧 / %u ms（%.1f fps）\n", (unsigned)sent, (unsigned)dur,
       dur ? sent * 1000.0 / dur : 0.0);
  if (s0) s0->set_quality(s0, gQuality);   // 还原单帧质量
  client.stop();
  gStreamBusy = false;
}

// ---------------------------------------------------------------------------
// 串口命令
// ---------------------------------------------------------------------------
static void help() {
  LOGS("?         帮助");
  LOGS("i         重扫 SCCB 并读 chip id");
  LOGS("j         抓一帧并打印字节数");
  LOGS("f0..f6    切分辨率（0=320x240 … 6=2592x1944）");
  LOGS("q0..q63   JPEG 质量，数字越小越清晰");
  LOGS("r         重新初始化摄像头");
  LOGS("w SSID PW 连接路由器/手机热点（以最后一个空格分隔，SSID 可含空格），存进板子，掉电不丢");
  LOGS("c         清除已保存的 WiFi（AP 仍然可以连）");
  LOGS("s         扫描周围 2.4 GHz AP，看热点到底可不可见");
  LOGS("n         打印 STA 连接状态与 IP");
  LOGS("p IP      钉死静态 IP（如 p 192.168.137.50），p 0 清除；DHCP 发不出地址时用");
  LOGS("m         切换水平镜像（本模块默认已开）");
  LOGS("v         切换垂直翻转");
}

static void handleCmd(const String &cmd) {
  if (cmd.length() == 0) return;
  char c = cmd[0];
  switch (c) {
    case '?': help(); break;
    case 'i': {
      LOGS("[cmd] 重新探测");
      Wire.end();
      probeChip(true);
      Wire.end();
      Wire.begin(PIN_SCCB_SDA, PIN_SCCB_SCL, 100000);
      break;
    }
    case 'j': {
      if (!camOK) { LOGS("[cmd] 摄像头未初始化"); break; }
      camera_fb_t *fb = grab();
      if (!fb) LOGS("[cmd] 取帧超时");
      else {
        LOGF("[cmd] 一帧 %ux%u %u 字节, format=%d\n",
                      fb->width, fb->height, (unsigned)fb->len, (int)fb->format);
        esp_camera_fb_return(fb);
      }
      break;
    }
    case 'f': {
      int i = cmd.substring(1).toInt();
      if (i < 0 || i >= kFsCount) { LOGS("[cmd] 档位范围 0..6"); break; }
      if (i == gFsIdx) { LOGF("[cmd] 已是 %s\n", kFs[i].name); break; }
      gFsIdx = (uint8_t)i;
      saveCamCfg();
      // 关键：fb 缓冲是在 esp_camera_init() 里按当时的分辨率分配的，
      // 只调 set_framesize() 不重建缓冲，大分辨率会持续 FB-OVF（数据写不进缓冲）。
      LOGF("[cmd] 分辨率 -> %s，重建帧缓存…\n", kFs[i].name);
      esp_camera_deinit();
      camOK = camInit();
      LOGS(camOK ? "[cmd] 重建成功" : "[cmd] 重建失败");
      break;
    }
    case 'q': {
      int q = cmd.substring(1).toInt();
      if (q >= 0 && q <= 63) {
        gQuality = (uint8_t)q;
        sensor_t *s = esp_camera_sensor_get();
        if (s) s->set_quality(s, q);
        saveCamCfg();
        LOGF("[cmd] 质量 -> %d\n", q);
      }
      break;
    }
    case 'r': {
      LOGS("[cmd] 重新初始化摄像头");
      esp_camera_deinit();
      camOK = camInit();
      LOGS(camOK ? "[cmd] 初始化成功" : "[cmd] 初始化失败");
      break;
    }
    case 'w': {
      // 以最后一个空格分隔 SSID 与密码：手机热点的 SSID 常带空格（如 "Redmi Note13"），
      // 按第一个空格切会把 SSID 截断。密码含空格的情况极少，这里取不到。
      String rest = cmd.substring(1);
      rest.trim();
      int sp = rest.lastIndexOf(' ');
      if (!rest.length()) {
        LOGS("[cmd] 用法: w <SSID> <密码>   例如: w NJU-WLAN 12345678");
        break;
      }
      String ssid = (sp < 0) ? rest : rest.substring(0, sp);
      String pass = (sp < 0) ? String("") : rest.substring(sp + 1);
      ssid.trim();
      pass.trim();
      if (!ssid.length()) { LOGS("[cmd] SSID 为空"); break; }
      prefs.begin("wifi", false);
      prefs.putString("ssid", ssid);
      prefs.putString("pass", pass);
      prefs.end();
      LOGF("[cmd] 已保存 %s，正在连接…（AP 不会关，随时还能连回来）\n", ssid.c_str());
      // 若上一次还在 connecting，直接 begin 会被驱动拒绝（sta is connecting, cannot set config）
      WiFi.disconnect(true);
      delay(200);
      WiFi.begin(ssid.c_str(), pass.c_str());
      break;
    }
    case 's': {
      LOGS("[cmd] 扫描周围 AP（2.4 GHz，约 3 秒；扫描期间 AP 会短暂中断）");
      int n = WiFi.scanNetworks();
      if (n < 0) { LOGF("  扫描被拒绝，code=%d（STA 正在连接时驱动不允许扫描）\n", n); break; }
      if (n == 0) { LOGS("  一个都没扫到"); break; }
      for (int i = 0; i < n; i++) {
        LOGF("  %-24s RSSI %4d  ch%2d  %s\n",
             WiFi.SSID(i).c_str(), (int)WiFi.RSSI(i), (int)WiFi.channel(i),
             WiFi.encryptionType(i) == WIFI_AUTH_OPEN ? "open" : "加密");
      }
      LOGS("  注意：这里只列 2.4 GHz。手机热点若是 5 GHz 频段，本板根本看不到。");
      WiFi.scanDelete();
      break;
    }
    case 'n': {
      wl_status_t st = WiFi.status();
      const char *nm = "?";
      switch (st) {
        case WL_IDLE_STATUS:     nm = "IDLE"; break;
        case WL_NO_SSID_AVAIL:   nm = "扫不到该 SSID"; break;
        case WL_SCAN_COMPLETED:  nm = "扫描完成"; break;
        case WL_CONNECTED:       nm = "已连接"; break;
        case WL_CONNECT_FAILED:  nm = "连接失败"; break;
        case WL_CONNECTION_LOST: nm = "连接丢失"; break;
        case WL_DISCONNECTED:    nm = "未连接"; break;
        default: break;
      }
      LOGF("[net] status=%d(%s) STA_IP=%s AP_IP=%s\n", (int)st, nm,
           WiFi.localIP().toString().c_str(), WiFi.softAPIP().toString().c_str());
      break;
    }
    case 'm': {
      prefs.begin("cam", false);
      int hm = prefs.getInt("hmir", 1);
      hm = hm ? 0 : 1;
      prefs.putInt("hmir", hm);
      prefs.end();
      sensor_t *s = esp_camera_sensor_get();
      if (s) s->set_hmirror(s, hm);
      LOGF("[cmd] 水平镜像 -> %s\n", hm ? "开" : "关");
      break;
    }
    case 'v': {
      prefs.begin("cam", false);
      int vf = prefs.getInt("vfl", 0);
      vf = vf ? 0 : 1;
      prefs.putInt("vfl", vf);
      prefs.end();
      sensor_t *s = esp_camera_sensor_get();
      if (s) s->set_vflip(s, vf);
      LOGF("[cmd] 垂直翻转 -> %s\n", vf ? "开" : "关");
      break;
    }
    case 'p': {
      String a = cmd.substring(1);
      a.trim();
      prefs.begin("wifi", false);
      if (!a.length() || a == "0") {
        prefs.remove("ip");
        prefs.end();
        LOGS("[cmd] 已清除静态 IP，重启后回到 DHCP");
        break;
      }
      IPAddress ip, gw, mask(255, 255, 255, 0);
      if (!ip.fromString(a)) {
        prefs.end();
        LOGS("[cmd] 格式: p 192.168.137.50  （p 0 = 清除）");
        break;
      }
      gw = ip; gw[3] = 1;
      prefs.putString("ip", a);
      String ssid = prefs.getString("ssid", "");
      String pass = prefs.getString("pass", "");
      prefs.end();
      WiFi.config(ip, gw, mask);
      WiFi.disconnect(true);
      delay(200);
      LOGF("[cmd] 静态 IP %s / 网关 %s，重连…\n", ip.toString().c_str(), gw.toString().c_str());
      if (ssid.length()) WiFi.begin(ssid.c_str(), pass.c_str());
      break;
    }
    case 'c': {
      prefs.begin("wifi", false);
      prefs.clear();
      prefs.end();
      WiFi.disconnect(true);
      LOGS("[cmd] 已清除 WiFi 凭据。AP: OV5640-TEST 仍在");
      break;
    }
    default:
      LOGF("[cmd] 未知命令: %s（? 看帮助）\n", cmd.c_str());
      break;
  }
}

static void feedChar(char c) {
  static String line;
  if (c == '\r') return;
  if (c == '\n') {
    handleCmd(line);
    line = "";
  } else if (line.length() < 96) {
    line += c;
  }
}

// ---------------------------------------------------------------------------
void setup() {
  Serial.begin(115200);    // 原生 USB（CDC on boot）
  Serial0.begin(115200);   // UART0 -> CH340
  delay(400);
  loadCamCfg();            // 恢复上次的分辨率/质量

  LOGS();
  LOGS("======================================================");
  LOGS(" ATK-MC5640 (OV5640) x ESP32-S3-N16R8  bring-up");
  LOGS("======================================================");
  LOGF("[1] chip=%s  cores=%d  cpu=%u MHz\n",
                ESP.getChipModel(), ESP.getChipCores(), (unsigned)getCpuFrequencyMhz());
  LOGF("    flash=%u MB  psram=%u MB (%s)\n",
                (unsigned)(ESP.getFlashChipSize() / (1024 * 1024)),
                (unsigned)(ESP.getPsramSize() / (1024 * 1024)),
                psramFound() ? "found" : "NOT FOUND");

  bool idOK = probeChip(true);
  Wire.end();

  if (!idOK) {
    LOGS();
    LOGS("[!] SCCB 自检未通过，不做 DVP 初始化。按顺序检查：");
    LOGS("    1) 模块 PWDN(pin17) 是否接 GND；接 3V3 等于关机");
    LOGS("    2) 模块 RESET(pin8) 是否接 3V3；接 GND 等于一直复位");
    LOGS("    3) SDA(12) / SCL(11) 是否接反");
    LOGS("    4) SDA、SCL 是否各有一个 4.7k 上拉到 3V3");
    LOGS("    5) 模块 VCC 是否真的量到 3.3 V");
    LOGS("    接线改好后输入 r 重新初始化，或按 RST 键重启。");
    return;
  }

  LOGS("[3] 初始化摄像头（DVP 8bit + JPEG）");
  camOK = camInit();
  if (!camOK) {
    LOGS("    DVP 通路未通，但 SCCB 正常 -> 先怀疑 D0-D7/PCLK/VSYNC/HREF 的顺序与接触");
    return;
  }

  LOGS("[4] 网络（AP + STA 同时开，连不上路由器也不影响看图）");
  prefs.begin("wifi", true);
  String ssid = prefs.getString("ssid", "");
  String pass = prefs.getString("pass", "");
  String staticIp = prefs.getString("ip", "");
  prefs.end();

  WiFi.mode(WIFI_AP_STA);
  WiFi.setAutoReconnect(true);
  WiFi.softAP(AP_SSID, AP_PASS);
  LOGF("    AP  : %s / %s  ->  http://%s/\n",
                AP_SSID, AP_PASS, WiFi.softAPIP().toString().c_str());
  // 静态 IP：Windows 移动热点的 ICS DHCP 在某些配置下不起作用，此时直接钉死地址
  if (staticIp.length()) {
    IPAddress ip, gw, mask(255, 255, 255, 0);
    if (ip.fromString(staticIp)) {
      gw = ip; gw[3] = 1;
      WiFi.config(ip, gw, mask);
      LOGF("    STA : 静态 IP %s\n", staticIp.c_str());
    }
  }
  if (ssid.length()) {
    LOGF("    STA : 连接 %s …\n", ssid.c_str());
    WiFi.begin(ssid.c_str(), pass.c_str());
  } else {
    LOGS("    STA : 未配置。串口输入  w <SSID> <密码>  配一次，写进板子，掉电不丢");
  }

  WiFi.onEvent([](WiFiEvent_t e, WiFiEventInfo_t info) {
    if (e == ARDUINO_EVENT_WIFI_STA_CONNECTED) {
      LOGS("[net] STA 已关联 AP，等 DHCP");
    } else if (e == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
      LOGF("[net] STA 断开 reason=%d\n", (int)info.wifi_sta_disconnected.reason);
      LOGS("      15=四次握手超时(密码错) 201=扫不到该 AP 205=关联被拒 2=认证过期");
    }
  });

  server.on("/",       handleRoot);
  server.on("/status", handleStatus);
  server.on("/jpg",    handleJpg);
  server.on("/set",    handleSet);
  server.on("/stream", handleStream);
  server.begin();
  LOGS("[5] 就绪。串口输入 ? 看命令");
  gStatMs = millis();
}

void loop() {
  if (camOK) server.handleClient();

  while (Serial.available())  feedChar((char)Serial.read());
  while (Serial0.available()) feedChar((char)Serial0.read());

  // STA 状态变化：连上就打印一次 IP，并起 mDNS
  static bool lastSta = false;
  static bool mdnsUp  = false;

  // 网页点了分辨率按钮：在这里重建帧缓存（放在请求之外，避免浏览器超时）
  if (gPendingFs >= 0) {
    int i = gPendingFs;
    gPendingFs = -1;
    esp_camera_deinit();
    camOK = camInit();
    LOGF("[cmd] 重建 %s %s\n", kFs[i].name, camOK ? "成功" : "失败");
  }

  bool staNow = (WiFi.status() == WL_CONNECTED);
  if (staNow != lastSta) {
    lastSta = staNow;
    if (staNow) {
      String ip = WiFi.localIP().toString();
      LOGF("[net] STA 已连上 %s  IP=%s\n", WiFi.SSID().c_str(), ip.c_str());
      LOGF("[net] 电脑连同一个路由器，浏览器开 http://%s/  —— 这样不断网\n", ip.c_str());
      if (!mdnsUp && MDNS.begin("ov5640")) {
        MDNS.addService("http", "tcp", 80);
        mdnsUp = true;
        LOGS("[net] 也可以用 http://ov5640.local/");
      }
    } else {
      LOGS("[net] STA 断开，将自动重连；AP 仍可用");
    }
  }

  uint32_t now = millis();
  if (now - gStatMs >= 1000) {
    gFps = gFrameCnt;
    gFrameCnt = 0;
    gStatMs = now;
  }
}
