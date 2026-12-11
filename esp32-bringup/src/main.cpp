#include <Arduino.h>
#include <esp_timer.h>
#include <esp_system.h>
#include <cstring>
#include <cstdlib>
#include "core.h"
#include "board_check.h"

// Communication owns UART0. Native USB CDC is deliberately NOT enabled.
static HardwareSerial& uart=Serial0;
static char rx[128],response[1200];
static size_t rxLen=0,pending=0;
static bool discard=false,running=false,drag=false;
static uint32_t bootId=0,runId=0,hz=100,generated=0,sent=0,txDropped=0;
static Deadline schedule;
static Generator generator;

static void reply(uint32_t id,const char* kind,const char* json) {
  const int n=snprintf(response,sizeof(response),"R,1,%lu,%s,%s\n",(unsigned long)id,kind,json);
  pending=n>0 && size_t(n)<sizeof(response)?size_t(n):0;
}
static void error(uint32_t id,const char* reason) {
  char data[160];snprintf(data,sizeof(data),"{\"error\":\"%s\"}",reason);reply(id,"ERROR",data);
}
static void status(uint32_t id,const char* kind) {
  char data[600];
  snprintf(data,sizeof(data),"{\"run\":\"%08lx\",\"boot\":\"%08lx\",\"running\":%s,"
    "\"rate_hz\":%lu,\"mode\":\"%s\",\"generated\":%lu,\"sent\":%lu,"
    "\"tx_dropped\":%lu,\"missed_periods\":%llu,\"late_calls\":%llu,"
    "\"lateness_max_us\":%llu,\"lateness_total_us\":%llu,\"simulation\":true}",
    (unsigned long)runId,(unsigned long)bootId,running?"true":"false",(unsigned long)hz,
    drag?"drag":"tap",(unsigned long)generated,(unsigned long)sent,(unsigned long)txDropped,
    (unsigned long long)schedule.missed,(unsigned long long)schedule.lateCalls,
    (unsigned long long)schedule.maxLate,(unsigned long long)schedule.totalLate);
  reply(id,kind,data);
}
static bool uintArg(const char* s,uint32_t& out) {
  if(!s||!*s) return false;
  for(auto* p=s;*p;p++) if(*p<'0'||*p>'9') return false;
  char* end=nullptr;const unsigned long long value=strtoull(s,&end,10);
  if(*end||value>0xffffffffULL) return false;
  out=(uint32_t)value;return true;
}
static void commandLine(char* line) {
  const size_t len=strlen(line);
  if(!len||line[0]==','||line[len-1]==','||strstr(line,",,")) {error(0,"empty field");return;}
  char* args[8];size_t n=0;char* save=nullptr;
  for(char* p=strtok_r(line,",",&save);p&&n<8;p=strtok_r(nullptr,",",&save)) args[n++]=p;
  uint32_t id=0;
  if(n<4||strcmp(args[0],"C")||strcmp(args[1],"1")||!uintArg(args[2],id)||id==0) {
    error(0,"invalid request");return;
  }
  const char* cmd=args[3];
  if(!strcmp(cmd,"START")) {
    uint32_t rate=0;
    if(n!=6||!uintArg(args[4],rate)||(rate!=10&&rate!=50&&rate!=100)||
       (strcmp(args[5],"tap")&&strcmp(args[5],"drag"))) {error(id,"START needs rate 10/50/100 and tap/drag");return;}
    if(running) {error(id,"STOP before START");return;}
    hz=rate;drag=!strcmp(args[5],"drag");runId=esp_random();
    generated=sent=txDropped=0;schedule.start(hz,esp_timer_get_time());running=true;
    status(id,"START");return;
  }
  if(n!=4) {error(id,"wrong argument count");return;}
  if(!strcmp(cmd,"STOP")) {running=false;status(id,"STOP");}
  else if(!strcmp(cmd,"STATUS")) status(id,"STATUS");
  else if(!strcmp(cmd,"PING")) reply(id,"PONG","{}");
  else if(!strcmp(cmd,"INFO")) {
    char data[900],tagged[960];boardInfo(data,sizeof(data));
    snprintf(tagged,sizeof(tagged),"{\"boot\":\"%08lx\",%s",(unsigned long)bootId,data+1);
    reply(id,"INFO",tagged);
  } else if(!strcmp(cmd,"SELFTEST")) {
    if(running) {error(id,"STOP before SELFTEST");return;}
    char data[700];boardSelfTest(data,sizeof(data));reply(id,"SELFTEST",data);
  } else error(id,"unknown command");
}
void setup() {
  uart.setRxBufferSize(512);uart.setTxBufferSize(2048);uart.begin(115200);
  bootId=esp_random();
  char data[90];snprintf(data,sizeof(data),"{\"boot\":\"%08lx\",\"reset_reason\":%u}",
      (unsigned long)bootId,(unsigned)esp_reset_reason());
  reply(0,"BOOT",data); // Optional notice; host can always request INFO later.
}
void loop() {
  // One pending control response has priority. Never interleave two text frames.
  if(pending && uart.availableForWrite()>=(int)pending) {
    uart.write((const uint8_t*)response,pending);pending=0;
  }
  for(unsigned work=0;!pending && uart.available() && work<128;work++) {
    const char c=uart.read();
    if(discard) {if(c=='\n') discard=false;continue;}
    if(c=='\r') continue;
    if(c=='\n') {rx[rxLen]=0;if(rxLen) commandLine(rx);rxLen=0;}
    else if(rxLen<sizeof(rx)-1) rx[rxLen++]=c;
    else {rxLen=0;discard=true;error(0,"command too long");}
  }
  if(running && schedule.due(esp_timer_get_time())) {
    if(generated==0xffffffffu) {running=false;return;}
    const Point point=generator.next(generated,hz,drag);
    ++generated;
    char frame[65];const size_t n=eventLine(frame,sizeof(frame),runId,generated,esp_timer_get_time(),point);
    // A full frame must fit before writing; no per-event blocking Serial.printf().
    if(!pending && n && uart.availableForWrite()>=(int)n) {
      const size_t written=uart.write((const uint8_t*)frame,n);
      if(written==n) sent++;else txDropped++;
    } else txDropped++;
  }
  yield();
}

