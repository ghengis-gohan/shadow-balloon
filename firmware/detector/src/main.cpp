// spectro-bridge: clocks a Hamamatsu C12880MA and sends each spectrum to the Jetson.
//
// Why a board at all: the sensor needs a 5 V clock and start pulse, and it answers
// with an ANALOG voltage per pixel. The Jetson's 40-pin header has no analog inputs
// and its pins are 3.3 V only, so it cannot read the sensor directly.
//
// Wiring (match the names to your breakout's labels or the datasheet pinout):
//   sensor +5V    -> Uno 5V
//   sensor GND    -> Uno GND
//   sensor CLK    -> Uno D3
//   sensor ST     -> Uno D2
//   sensor VIDEO  -> Uno A0
//   sensor TRG, EOS: leave unconnected
//   Uno USB       -> Jetson USB (power and data; shows up as /dev/spectro)
//
// Output, 115200 baud: one line per frame, 288 comma-separated counts (0..1023).
// Lines starting with '#' are comments. Send "I <n>\n" to change the exposure
// (n = extra clock cycles the start pulse is held; bigger = brighter).
#include <Arduino.h>

const uint8_t PIN_ST = 2;
const uint8_t PIN_CLK = 3;
const uint8_t PIN_VIDEO = A0;
const uint16_t NPIX = 288;

uint16_t frame[NPIX];          // 576 of the Uno's 2048 bytes of RAM
uint32_t exposureClocks = 200;

inline void clockPulse() {
  digitalWrite(PIN_CLK, HIGH);
  delayMicroseconds(1);
  digitalWrite(PIN_CLK, LOW);
  delayMicroseconds(1);
}

void readFrame() {
  // Start pulse high: the sensor integrates light while ST is high (plus a fixed tail).
  digitalWrite(PIN_CLK, LOW);
  clockPulse();
  digitalWrite(PIN_ST, HIGH);
  for (uint32_t i = 0; i < exposureClocks; i++) clockPulse();
  digitalWrite(PIN_ST, LOW);

  // The sensor finishes integrating and shifts out its pipeline before pixel 1.
  for (uint8_t i = 0; i < 87; i++) clockPulse();

  // One pixel per clock.
  for (uint16_t i = 0; i < NPIX; i++) {
    frame[i] = analogRead(PIN_VIDEO);
    clockPulse();
  }
}

void handleCommand() {
  // "I 500" sets the exposure.
  if (Serial.peek() == 'I') {
    Serial.read();
    long n = Serial.parseInt();
    if (n >= 6 && n <= 200000) {
      exposureClocks = n;
      Serial.print(F("# exposure clocks = "));
      Serial.println(exposureClocks);
    }
  } else {
    Serial.read();             // discard anything else
  }
}

void setup() {
  pinMode(PIN_CLK, OUTPUT);
  pinMode(PIN_ST, OUTPUT);
  digitalWrite(PIN_CLK, LOW);
  digitalWrite(PIN_ST, LOW);
  Serial.begin(115200);
  Serial.println(F("# spectro-bridge v1, 288 px, send 'I <n>' to set exposure"));
}

void loop() {
  while (Serial.available()) handleCommand();
  readFrame();
  for (uint16_t i = 0; i < NPIX; i++) {
    Serial.print(frame[i]);
    Serial.print(i + 1 < NPIX ? ',' : '\n');
  }
}
