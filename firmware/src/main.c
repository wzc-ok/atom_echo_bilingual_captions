#include <stdbool.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "driver/gpio.h"
#include "driver/i2s_pdm.h"
#include "driver/rmt_tx.h"
#include "esp_bt.h"
#include "esp_bt_main.h"
#include "esp_bt_device.h"
#include "esp_gap_bt_api.h"
#include "esp_spp_api.h"
#include "esp_log.h"
#include "esp_random.h"
#include "nvs_flash.h"

#define NAME "ATOM Translate"
#define SAMPLES 320

// Version 1 always carries 16 kHz mono PCM16LE (kind 1), or mute heartbeat (2).
typedef struct __attribute__((packed)) {
    char magic[4];
    uint8_t version, kind;
    uint16_t length;
    uint32_t session, sequence;
    uint64_t sample;
    int16_t pcm[SAMPLES];
} frame_t;

static QueueHandle_t frames;
static i2s_chan_handle_t mic;
static rmt_channel_handle_t led;
static rmt_encoder_handle_t led_encoder;
static portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
static uint32_t connection, session;
static bool busy, congested;
static TaskHandle_t sender;

static void set_led(int mode) {
    uint8_t grb[] = {mode == 1 ? 16 : 0, mode == 2 ? 16 : 0, mode == 0 ? 12 : 0};
    rmt_symbol_word_t bits[24];
    for (int i = 0; i < 24; i++) {
        bool one = grb[i / 8] & (0x80 >> (i % 8));
        bits[i] = (rmt_symbol_word_t){.level0=1,.duration0=one?6:3,.level1=0,.duration1=one?6:9};
    }
    rmt_transmit_config_t tx = {0};
    ESP_ERROR_CHECK(rmt_transmit(led, led_encoder, bits, sizeof(bits), &tx));
    ESP_ERROR_CHECK(rmt_tx_wait_all_done(led, 100));
}

static void gap_event(esp_bt_gap_cb_event_t event, esp_bt_gap_cb_param_t *p) {
    if (event == ESP_BT_GAP_CFM_REQ_EVT)
        esp_bt_gap_ssp_confirm_reply(p->cfm_req.bda, true);
    if (event == ESP_BT_GAP_PIN_REQ_EVT) {
        esp_bt_pin_code_t pin = {'1','2','3','4'};
        esp_bt_gap_pin_reply(p->pin_req.bda, true, 4, pin);
    }
}

static void spp_event(esp_spp_cb_event_t event, esp_spp_cb_param_t *p) {
    switch (event) {
    case ESP_SPP_INIT_EVT:
        ESP_ERROR_CHECK(esp_spp_start_srv(ESP_SPP_SEC_AUTHENTICATE, ESP_SPP_ROLE_SLAVE, 0, NAME));
        break;
    case ESP_SPP_START_EVT:
        ESP_ERROR_CHECK(esp_bt_gap_set_device_name(NAME));
        ESP_ERROR_CHECK(esp_bt_gap_set_scan_mode(ESP_BT_CONNECTABLE, ESP_BT_GENERAL_DISCOVERABLE));
        const uint8_t *mac = esp_bt_dev_get_address();
        ESP_LOGI("atom", "SPP ready: %02X:%02X:%02X:%02X:%02X:%02X",
                 mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
        break;
    case ESP_SPP_SRV_OPEN_EVT: {
        uint32_t id = esp_random();
        portENTER_CRITICAL(&lock);
        bool occupied = connection != 0;
        if (!occupied) {
            connection = p->srv_open.handle;
            session = id;
            busy = congested = false;
        }
        portEXIT_CRITICAL(&lock);
        if (occupied) esp_spp_disconnect(p->srv_open.handle);
        break;
    }
    case ESP_SPP_CLOSE_EVT:
        portENTER_CRITICAL(&lock);
        if (p->close.handle == connection) connection = 0;
        portEXIT_CRITICAL(&lock);
        break;
    case ESP_SPP_WRITE_EVT:
        portENTER_CRITICAL(&lock);
        if (p->write.handle == connection) {
            busy = false;
            congested = p->write.cong;
        }
        portEXIT_CRITICAL(&lock);
        break;
    case ESP_SPP_CONG_EVT:
        portENTER_CRITICAL(&lock);
        if (p->cong.handle == connection) congested = p->cong.cong;
        portEXIT_CRITICAL(&lock);
        break;
    default: break;
    }
    if (sender) xTaskNotifyGive(sender);
}

static void send_frames(void *arg) {
    frame_t frame;
    for (;;) {
        xQueueReceive(frames, &frame, portMAX_DELAY);
        uint32_t handle = 0;
        TickType_t start = xTaskGetTickCount();
        do {
            portENTER_CRITICAL(&lock);
            bool valid = connection && frame.session == session;
            if (valid && !busy && !congested) { handle = connection; busy = true; }
            portEXIT_CRITICAL(&lock);
            if (!valid || handle) break;
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(20));
        } while (xTaskGetTickCount() - start < pdMS_TO_TICKS(80));
        if (handle && esp_spp_write(handle, offsetof(frame_t, pcm) + frame.length, (uint8_t *)&frame) != ESP_OK) {
            portENTER_CRITICAL(&lock);
            if (handle == connection) busy = false;
            portEXIT_CRITICAL(&lock);
        }
    }
}

static void capture(void *arg) {
    frame_t f = {.magic={'A','E','C','1'},.version=1};
    bool muted=false, pressed=false;
    unsigned low=0;
    int previous_led=-1;
    uint64_t offset=0;
    uint32_t seq=0;
    for (;;) {
        size_t n=0;
        if (i2s_channel_read(mic, f.pcm, sizeof(f.pcm), &n, 200) != ESP_OK || n != sizeof(f.pcm)) {
            offset += SAMPLES;
            seq++;
            continue;
        }
        if (!gpio_get_level(GPIO_NUM_39)) {
            if (low < 3) low++;
            if (low == 3 && !pressed) { muted=!muted; pressed=true; }
        } else { low=0; pressed=false; }
        portENTER_CRITICAL(&lock);
        uint32_t id=session;
        bool connected=connection!=0;
        portEXIT_CRITICAL(&lock);
        int light = muted ? 2 : connected ? 1 : 0;
        if (light != previous_led) { set_led(light); previous_led=light; }
        f.kind = muted ? 2 : 1;
        f.length = muted ? 0 : sizeof(f.pcm);
        f.sequence=seq++;
        f.sample=offset;
        offset+=SAMPLES;
        f.session=id;
        if (connected) xQueueSend(frames, &f, 0);
    }
}

void app_main(void) {
    esp_err_t nvs = nvs_flash_init();
    if (nvs == ESP_ERR_NVS_NO_FREE_PAGES || nvs == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        nvs = nvs_flash_init();
    }
    ESP_ERROR_CHECK(nvs);
    gpio_config_t btn={.pin_bit_mask=1ULL<<39,.mode=GPIO_MODE_INPUT};
    ESP_ERROR_CHECK(gpio_config(&btn));
    rmt_tx_channel_config_t lamp={.gpio_num=27,.clk_src=RMT_CLK_SRC_DEFAULT,
        .resolution_hz=10000000,.mem_block_symbols=64,.trans_queue_depth=1};
    rmt_copy_encoder_config_t copy={0};
    ESP_ERROR_CHECK(rmt_new_tx_channel(&lamp,&led));
    ESP_ERROR_CHECK(rmt_new_copy_encoder(&copy,&led_encoder));
    ESP_ERROR_CHECK(rmt_enable(led));

    i2s_chan_config_t ch=I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0,I2S_ROLE_MASTER);
    ch.dma_frame_num=SAMPLES;
    ESP_ERROR_CHECK(i2s_new_channel(&ch,NULL,&mic));
    i2s_pdm_rx_config_t pdm={.clk_cfg=I2S_PDM_RX_CLK_DEFAULT_CONFIG(16000),
        .slot_cfg=I2S_PDM_RX_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT,I2S_SLOT_MODE_MONO),
        .gpio_cfg={.clk=33,.din=23}};
    pdm.slot_cfg.slot_mask=I2S_PDM_SLOT_RIGHT;
    ESP_ERROR_CHECK(i2s_channel_init_pdm_rx_mode(mic,&pdm));
    ESP_ERROR_CHECK(i2s_channel_enable(mic));

    frames=xQueueCreate(6,sizeof(frame_t));
    configASSERT(frames);
    ESP_ERROR_CHECK(esp_bt_controller_mem_release(ESP_BT_MODE_BLE));
    esp_bt_controller_config_t bt=BT_CONTROLLER_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_bt_controller_init(&bt));
    ESP_ERROR_CHECK(esp_bt_controller_enable(ESP_BT_MODE_CLASSIC_BT));
    ESP_ERROR_CHECK(esp_bluedroid_init());
    ESP_ERROR_CHECK(esp_bluedroid_enable());
    esp_bt_io_cap_t io=ESP_BT_IO_CAP_NONE;
    ESP_ERROR_CHECK(esp_bt_gap_set_security_param(ESP_BT_SP_IOCAP_MODE,&io,sizeof(io)));
    ESP_ERROR_CHECK(esp_bt_gap_register_callback(gap_event));
    ESP_ERROR_CHECK(esp_spp_register_callback(spp_event));
    esp_spp_cfg_t spp={.mode=ESP_SPP_MODE_CB,.enable_l2cap_ertm=true};
    ESP_ERROR_CHECK(esp_spp_enhanced_init(&spp));
    xTaskCreate(send_frames,"spp_audio",4096,NULL,5,&sender);
    xTaskCreate(capture,"pdm",4096,NULL,6,NULL);
}
