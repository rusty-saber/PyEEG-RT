/*
 * PyEEG-RT Acquisition Firmware  (ADS1115 -> binary serial)
 * ---------------------------------------------------------
 * Streams EEG samples from an ADS1115 to the PyEEG-RT host over USB serial.
 *
 *   - Samples at a fixed rate using a micros() scheduler (no blocking delay()).
 *   - Streams a compact BINARY frame per sample instead of text.
 *   - Reads DIFFERENTIALLY with a higher PGA gain so the biosignal is resolved.
 *   - Tags each frame with a wrapping sequence counter so the host can detect
 *     dropped samples, plus an XOR checksum for frame integrity.
 *
 * Frame layout (little-endian), CHANNELS = number of active channels:
 *   byte 0      : 0xAA            sync high
 *   byte 1      : 0x55            sync low
 *   byte 2      : seq (uint8)     increments every frame, wraps at 256
 *   byte 3..    : int16 sample per channel (2 bytes each, LE)
 *   last byte   : checksum = XOR of seq byte and every sample byte
 *
 * ---------------------------------------------------------------------------
 * HARDWARE CONSTRAINT -- READ THIS:
 * The ADS1115 maxes out at 860 samples/sec TOTAL, shared across channels, and
 * each single-shot read here blocks ~1.2 ms for its conversion, so sustained
 * per-channel rates are lower than the raw 860 SPS figure:
 *   - 1 channel  @ 250 Hz  -> comfortable (~250-350 Hz realistic ceiling)
 *   - 2 channels @ 250 Hz  (=500 SPS total) -> fine
 *   - 4 channels @ 250 Hz  (=1000 SPS) EXCEEDS the chip and will drop samples.
 * For real multi-channel EEG use a dedicated AFE (TI ADS1299, 8 ch) or at least
 * an ADS1015. The channel abstraction below makes that a drop-in change.
 * ---------------------------------------------------------------------------
 */

#include <Wire.h>
#include <Adafruit_ADS1X15.h>

// ---- User configuration ---------------------------------------------------
#define NUM_CHANNELS 1          // 1..2 recommended (see constraint above)
const uint32_t SAMPLE_RATE_HZ = 250;   // per-channel sampling rate; keep in sync with Python config
const adsGain_t ADC_GAIN = GAIN_FOUR;  // +/-1.024 V, 31.25 uV/LSB -- resolves the amplified EEG
const char* ADC_GAIN_NAME = "GAIN_FOUR";  // string form, sent in the boot header (keep matched to ADC_GAIN)

// Serial baud. 500000 is an EXACT divisor on a 16 MHz ATmega328 (Uno/Nano) ->
// 0% baud error. Do NOT use 460800 here: it has ~8% error at 16 MHz and
// corrupts bytes (which then show up as dropped samples). Must match Python.
const uint32_t SERIAL_BAUD = 500000;
// ---------------------------------------------------------------------------

// GAIN_FOUR => full scale +/-1.024 V over 16 bits => 1.024/32768 V/LSB.
// The host converts counts->volts using this same figure (see config.py).

Adafruit_ADS1115 ads;

const uint8_t SYNC_HI = 0xAA;
const uint8_t SYNC_LO = 0x55;

// Differential pin pairs, used when NUM_CHANNELS <= 2 (best CMRR for EEG).
// Channel 0 -> AIN0-AIN1, channel 1 -> AIN2-AIN3.
int16_t readChannelDifferential(uint8_t ch) {
  switch (ch) {
    case 0: return ads.readADC_Differential_0_1();
    case 1: return ads.readADC_Differential_2_3();
    default: return 0;
  }
}

// Single-ended fallback for 3-4 channel configs (loses differential CMRR).
int16_t readChannelSingleEnded(uint8_t ch) {
  return ads.readADC_SingleEnded(ch);
}

int16_t readChannel(uint8_t ch) {
#if NUM_CHANNELS <= 2
  return readChannelDifferential(ch);
#else
  return readChannelSingleEnded(ch);
#endif
}

uint32_t samplePeriodMicros;
uint32_t nextSampleMicros;
uint8_t  seq = 0;

void setup() {
  Serial.begin(SERIAL_BAUD);   // high baud so the transport is not the bottleneck
  Wire.begin();
  Wire.setClock(400000);  // 400 kHz I2C so per-conversion overhead stays low

  if (!ads.begin()) {
    // Emit a plain-text banner on failure so a human on a serial monitor sees it.
    // The host parser ignores anything that is not a valid 0xAA55 frame.
    Serial.println("ERR: ADS1115 not found");
    while (1) { delay(1000); }
  }
  ads.setGain(ADC_GAIN);
  ads.setDataRate(RATE_ADS1115_860SPS);  // fastest conversion the chip supports

  // Boot handshake header: one ASCII line the host reads right after opening the
  // port (the USB auto-reset makes this the first thing it sees) to verify that
  // channel count / sample rate / gain match. Prevents silent frame-size desync.
  Serial.print("#EEG,CH="); Serial.print(NUM_CHANNELS);
  Serial.print(",FS=");     Serial.print(SAMPLE_RATE_HZ);
  Serial.print(",GAIN=");   Serial.print(ADC_GAIN_NAME);
  Serial.print('\n');

  samplePeriodMicros = 1000000UL / SAMPLE_RATE_HZ;
  nextSampleMicros = micros();
}

void loop() {
  uint32_t now = micros();
  // Fire on schedule; (int32_t) cast handles micros() wraparound safely.
  if ((int32_t)(now - nextSampleMicros) < 0) {
    return;
  }
  nextSampleMicros += samplePeriodMicros;

  // Assemble one frame: sync, seq, samples, checksum.
  uint8_t frame[3 + 2 * NUM_CHANNELS + 1];
  frame[0] = SYNC_HI;
  frame[1] = SYNC_LO;
  frame[2] = seq;

  uint8_t checksum = seq;
  for (uint8_t ch = 0; ch < NUM_CHANNELS; ch++) {
    int16_t v = readChannel(ch);
    uint8_t lo = (uint8_t)(v & 0xFF);
    uint8_t hi = (uint8_t)((v >> 8) & 0xFF);
    frame[3 + 2 * ch]     = lo;
    frame[3 + 2 * ch + 1] = hi;
    checksum ^= lo;
    checksum ^= hi;
  }
  frame[3 + 2 * NUM_CHANNELS] = checksum;

  Serial.write(frame, sizeof(frame));
  seq++;  // wraps at 256; host reconstructs gaps modulo 256
}
