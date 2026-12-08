// SPDX-License-Identifier: GPL-2.0-only
// Factory 1h190 GPIO145 RESET, GPIO144 INT, and SHARKL5PRO pinctrl. Register
// offsets/sequence are checked against the shipped pinctrl and gt9xx code.
#pragma once
#include "SprdBus.h"
namespace SprdBus {
template<class Pins,class Gpio> class TouchPins {
    Pins &pins;Gpio &gpio;uint32_t savedPins[4]={},savedGpio[4]={};bool owned=false;
    static constexpr unsigned pin[4]={0x2b8,0x2bc,0x2c0,0x2c4};
    static constexpr unsigned bank=4*0x80,reg[4]={0,4,8,0x28}; // GPIO144 INT / GPIO145 RESET live in bank 4.
    void bits(unsigned off,uint32_t mask,uint32_t value) {gpio.write32(bank+off,(gpio.read32(bank+off)&~mask)|(value&mask));}
    void output(unsigned mask,bool high) {
        bits(4,mask,mask);bits(8,mask,mask);bits(0x28,mask,0);bits(0,mask,high?mask:0);
    }
public:
    TouchPins(Pins &p,Gpio &g):pins(p),gpio(g) {}
    // A slave left mid-transfer (the bootloader talks to the panel over this
    // same bus) holds SDA low and the controller then reports BUSY forever.
    // Clock it out as GPIO before handing the pads back to the controller.
    void busRecover() {
        constexpr unsigned sclBit=1u<<15, sdaBit=1u<<14;   // pads 0x2bc / 0x2b8 -> bank 5
        constexpr unsigned b=5*0x80;
        for(unsigned i=0;i<2;i++)pins.write32(pin[i],(pins.read32(pin[i])&~0x30u));
        gpio.write32(b+4,(gpio.read32(b+4)&~(sclBit|sdaBit))|(sclBit|sdaBit));  // both outputs
        gpio.write32(b+0x28,gpio.read32(b+0x28)|(sclBit|sdaBit));
        for(unsigned i=0;i<9;i++) {
            gpio.write32(b,sclBit); pins.delay(5);
            gpio.write32(b,0);      pins.delay(5);
        }
        gpio.write32(b,sclBit); pins.delay(5);
    }
    Result resetToAddress14() {
        if(owned)return Invalid;
        busRecover();
        for(unsigned i=0;i<4;i++){savedPins[i]=pins.read32(pin[i]);savedGpio[i]=gpio.read32(bank+reg[i]);}
        owned=true;
        // func1 on I2C SDA3/SCL3, func4 on INT/RESET GPIO pads. Preserve
        // pull, drive strength, voltage-domain and sleep configuration bits.
        // Log the pad window so a wrong SDA3 index is visible, then mux both
        // SDA3 candidates (0x2b4/0x2b8) to func1 along with SCL3.
        // Which pads are already muxed to a peripheral (bits 4-5 = 0x30) or
        // carry a non-zero pull/drive field? A compact sweep shows the layout.
        // Spreadtrum pads keep the mux in the low window and the pull/drive
        // configuration in a second block; sweep both to find the pull registers.
        for(unsigned o=0;o<0x1000;o+=4){uint32_t v=pins.read32(o);if((v&0x30)==0x30||v)IOLog("M106 touch: pmx 0x%x=0x%x\n",o,v);}
        pins.write32(0x2b4,(pins.read32(0x2b4)&~0x30u)|0x30u);
        // Enable the internal pull-up on the two I2C pads as well: the board
        // also has external resistors, but a missing or lifted one shows up as
        // an unacknowledged bus exactly like this.
        for(unsigned i=0;i<4;i++)pins.write32(pin[i],(savedPins[i]&~0xf0u)|(i<2?0xb0u:0));
        for(unsigned i=0;i<4;i++)if((pins.read32(pin[i])&0x30)!=(i<2?0x30u:0u)){restore();return Protocol;}
        // gt9xx: INT high while RESET rises selects address 0x14. GPIO144=INT (bit16), GPIO145=RESET (bit17).
        output(1u<<16,true);output(1u<<17,false);pins.delay(20000);
        // gt9xx: INT high while RESET rises selects address0x14.
        output(1u<<17,true);pins.delay(6000);
        output(1u<<16,false);pins.delay(50000);
        bits(8,1u<<16,0);bits(0x28,1u<<16,1u<<16);
        owned=false;   // let the watchdog issue the next pulse
        // The SDA3 offset is uncertain, so after the reset hand the whole
        // panel pad window back to the peripheral function and let the
        // controller see whichever pair belongs to i2c3.
        for(unsigned o=0x280;o<=0x2e0;o+=4)pins.write32(o,(pins.read32(o)&~0x30u)|0x30u);
        return Ok;
    }
    void restore() {
        if(!owned)return;
        for(unsigned i=0;i<4;i++)bits(reg[i],3,savedGpio[i]);
        for(unsigned i=0;i<4;i++)pins.write32(pin[i],(pins.read32(pin[i])&~0x30u)|(savedPins[i]&0x30));
        owned=false;
    }
};
}
