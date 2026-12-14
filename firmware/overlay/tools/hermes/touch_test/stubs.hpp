#pragma once
#include <functional>
#include <atomic>
#include <utility>
#include <vector>
#include <deque>
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <cstdio>
#define ESP_LOGW(...) do{}while(0)
#define ESP_LOGD(...) do{}while(0)
#define ESP_LOGI(...) do{}while(0)
#define ESP_OK 0
#define pdPASS 1
#define pdMS_TO_TICKS(X) (X)
#define GPIO_MODE_INPUT 1
#define I2C_CLK_SRC_DEFAULT 0
#define I2C_ADDR_BIT_LEN_7 0
#define GPIO_NUM_39 39
#define GPIO_NUM_38 38
using i2c_master_bus_handle_t = void*;
using i2c_master_dev_handle_t = void*;
struct i2c_master_bus_config_t {int i2c_port,sda_io_num,scl_io_num,clk_source,glitch_ignore_cnt;struct{bool enable_internal_pullup;}flags;};
struct i2c_device_config_t{int dev_addr_length,device_address,scl_speed_hz;};
int xTaskCreate(void(*)(void*),const char*,int,void*,int,void*){ return 1; }
int64_t esp_timer_get_time(){return 0;}
void vTaskDelay(int){}
void vTaskDelete(void*){}
void esp_rom_delay_us(int){}
int gpio_set_direction(int pin,int mode){assert(pin==39||pin==38);assert(mode==GPIO_MODE_INPUT);return 0;}
int i2c_new_master_bus(i2c_master_bus_config_t* c,void**){assert(c->i2c_port==1&&c->sda_io_num==39&&c->scl_io_num==38);return 0;}
int i2c_master_bus_add_device(void*,i2c_device_config_t* c,void**){assert(c->device_address==0x53&&c->scl_speed_hz==400000);return 0;}
int i2c_master_bus_rm_device(void*){return 0;}
int i2c_del_master_bus(void*){return 0;}
bool online=true;
int i2c_master_probe(void*,int adr,int ms){assert(adr==0x53&&ms==20);return online?0:-1;}
using bytes=std::vector<uint8_t>;
std::deque<bytes> tx,rx;
int i2c_master_transmit(void*, const uint8_t* b,size_t n,int ms){assert(ms==20);tx.emplace_back(b,b+n);return 0;}
int i2c_master_receive(void*,uint8_t* b,size_t n,int ms){assert(ms==20);if(rx.empty())return -1;auto val=rx.front();rx.pop_front();assert(n==val.size());memcpy(b,val.data(),val.size());return 0;}
