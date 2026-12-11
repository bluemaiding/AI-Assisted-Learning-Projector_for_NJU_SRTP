#include "board_check.h"
#include <Arduino.h>
#include <esp_system.h>
#include <esp_heap_caps.h>
#include <esp_psram.h>
#include <esp_arduino_version.h>
#include <cstdint>

void boardInfo(char* out,size_t cap) {
  snprintf(out,cap,
    "{\"firmware\":\"bringup-1.0.0\",\"protocol\":1,\"chip\":\"%s\","
    "\"cores\":%u,\"revision\":%u,\"arduino\":\"%s\",\"idf\":\"%s\","
    "\"flash_bytes\":%lu,\"psram_bytes\":%lu,\"psram_heap_bytes\":%lu,\"free_psram_bytes\":%lu,"
    "\"internal_free_bytes\":%u,\"internal_min_free_bytes\":%u,\"reset_reason\":%u,"
    "\"expected_flash_bytes\":16777216,\"expected_psram_bytes\":8388608,"
    "\"capacity_match\":%s,\"transport\":\"UART0_COM_115200\",\"simulation\":true}",
    ESP.getChipModel(),ESP.getChipCores(),ESP.getChipRevision(),ESP_ARDUINO_VERSION_STR,
    ESP.getSdkVersion(),(unsigned long)ESP.getFlashChipSize(),
    // Physical chip capacity is NOT the heap allocator's usable total.
    (unsigned long)esp_psram_get_size(),(unsigned long)ESP.getPsramSize(),(unsigned long)ESP.getFreePsram(),
    (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT),
    (unsigned)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL|MALLOC_CAP_8BIT),
    (unsigned)esp_reset_reason(),
    ESP.getFlashChipSize()==16*1024*1024 && esp_psram_get_size()==8*1024*1024?"true":"false");
}
void boardSelfTest(char* out,size_t cap) {
  constexpr size_t BYTES=256*1024,WORDS=BYTES/sizeof(uint32_t);
  const size_t before=heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
  auto* p=(volatile uint32_t*)heap_caps_malloc(BYTES,MALLOC_CAP_SPIRAM|MALLOC_CAP_8BIT);
  if(!p) {
    snprintf(out,cap,"{\"ok\":false,\"error\":\"PSRAM allocation failed\",\"bytes\":%u}",(unsigned)BYTES);
    return;
  }
  uint32_t patterns[]={0,0xffffffff,0xaaaaaaaa,0x55555555,0};
  uint32_t errors=0,first=0,expected=0,actual=0;
  for(size_t pass=0;pass<5;pass++) {
    for(size_t i=0;i<WORDS;i++) {
      p[i]=pass==4?(uint32_t(i)*2654435761u)^0x13579bdfu:patterns[pass];
      if((i&4095)==0) yield();
    }
    for(size_t i=0;i<WORDS;i++) {
      const uint32_t want=pass==4?(uint32_t(i)*2654435761u)^0x13579bdfu:patterns[pass];
      const uint32_t got=p[i]; // volatile: force reads, do not optimize the test away
      if(got!=want) {
        if(errors==0) {first=i*4;expected=want;actual=got;}
        errors++;
      }
      if((i&4095)==0) yield();
    }
  }
  heap_caps_free((void*)p);
  snprintf(out,cap,"{\"ok\":%s,\"bytes\":%u,\"passes\":5,\"errors\":%lu,"
    "\"first_error_byte\":%ld,\"expected_word\":%lu,\"actual_word\":%lu,"
    "\"free_psram_before\":%u,\"free_psram_after\":%u,\"coverage\":\"allocated_256KiB_only\"}",
    errors==0?"true":"false",(unsigned)BYTES,(unsigned long)errors,
    errors?(long)first:-1L,(unsigned long)expected,(unsigned long)actual,
    (unsigned)before,(unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
}
