/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * A UEFI application that leaves boot services the way a loader does and then
 * writes to the PL011 directly, to tell apart "the handoff is broken" from
 * "Windows stops for its own reasons": whatever this prints, it printed after
 * ExitBootServices returned, with the firmware already gone.
 */

typedef unsigned long long u64;
typedef unsigned int u32;

#define BS_GET_MEMORY_MAP 56
#define BS_EXIT_BOOT_SERVICES 232
#define ST_BOOT_SERVICES 96

static volatile u32*const uart=(volatile u32*)0x6000;

static void put(char c){
	while(uart[6]&0x20);
	uart[0]=(u32)(unsigned char)c;
}

static void say(const char*text){
	for(;*text;text++)put(*text);
}

static void hex(u64 value){
	put(' ');
	for(int shift=60;shift>=0;shift-=4){
		unsigned digit=(value>>shift)&15;
		put(digit<10?'0'+digit:'a'+digit-10);
	}
}

static unsigned char map[131072];

u64 efi_main(void*image,void*system){
	unsigned char*bs=*(unsigned char**)((unsigned char*)system+ST_BOOT_SERVICES);
	u64(*get_map)(u64*,void*,u64*,u64*,u32*)=*(void**)(bs+BS_GET_MEMORY_MAP);
	u64(*exit_bs)(void*,u64)=*(void**)(bs+BS_EXIT_BOOT_SERVICES);
	say("\r\nexitprobe: before ExitBootServices\r\n");
	u64 size=sizeof(map),key=0,stride=0;
	u32 version=0;
	u64 status=get_map(&size,map,&key,&stride,&version);
	say("exitprobe: GetMemoryMap");
	hex(status);
	hex(size);
	say("\r\n");
	if(status)goto park;
	status=exit_bs(image,key);
	if(status){
		/* The key goes stale if anything changed: fetch it once more. */
		size=sizeof(map);
		if(!get_map(&size,map,&key,&stride,&version))status=exit_bs(image,key);
	}
	say("exitprobe: ExitBootServices returned");
	hex(status);
	say("\r\n");
	for(u64 i=0;i<16;i++){
		say("exitprobe: alive");
		hex(i);
		say("\r\n");
		for(volatile u64 spin=0;spin<2000000;spin++);
	}
	say("exitprobe: done\r\n");
	park:
	for(;;)__asm__ __volatile__("wfe");
	return 0;
}
