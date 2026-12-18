#pragma once
// ============================================================================
// 接线表：ATK-MC5640（OV5640 裸模块，2x9 = 18 pin）-> ESP32-S3-N16R8
// 改线只需要改本文件；改完务必回 README.md 的接线表同步。
// ============================================================================

// ---- SCCB（I2C 兼容，100 kHz 够用）----
#define PIN_SCCB_SDA   12
#define PIN_SCCB_SCL   11

// ---- DVP 8 位数据 ----
// 注：D3 与 D4 在实物接线上互换了（实测 JPEG 头 "JFIF" 被打成 "RFQF"，
// 即每个字节的 bit3/bit4 对调）。这里按实物接法映射，不必拆线。
// 若日后把两根杜邦线换回 D3->7、D4->15，则本处也要换回来。
#define PIN_D0          4
#define PIN_D1          5
#define PIN_D2          6
#define PIN_D3         15
#define PIN_D4          7
#define PIN_D5         16
#define PIN_D6         17
#define PIN_D7         18

// ---- 像素与同步 ----
#define PIN_PCLK        8
#define PIN_VSYNC       9
#define PIN_HREF       10

// ---- 时钟 ----
// 模块板载 24 MHz 有源晶振，XCLK 不需要主控提供。
// 但为规避部分驱动版本对 pin_xclk = -1 的处理差异，这里给一个“空脚”：
// GPIO21 不接任何线，驱动照常输出时钟，无副作用。
#define PIN_XCLK       21

// ---- 控制脚 ----
// 硬件接死：PWDN -> GND（掉电为高有效），RESET -> 3V3（复位为低有效）
// 如需软控制，改成 GPIO13 / GPIO14，并在 README 里同步。
#define PIN_PWDN       -1
#define PIN_RESET      -1
