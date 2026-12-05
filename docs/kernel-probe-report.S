// primary: runs at kernel VA inside KeBugCheckEx(code,p1,p2,p3,p4)
	mov x19,x0
	mov x20,x1
	mov x21,x2
	mov x22,x3
	mov x23,#1
1:	movz w0,#3
	movk w0,#0xc400,lsl #16      // PSCI CPU_ON (64-bit)
	mov x1,x23                   // target MPIDR
	ldr x2,sec_pa                // physical entry, MMU off
	cmp x23,#1
	csel x3,x19,x3,eq
	cmp x23,#2
	csel x3,x20,x3,eq
	cmp x23,#3
	csel x3,x21,x3,eq
	hvc #0
	add x23,x23,#1
	cmp x23,#4
	b.ne 1b
	b .
	.balign 8
sec_pa:	.quad 0
// secondary: physical, MMU off; x0 = value, MPIDR.Aff0 = slot
sec:	mov x19,x0
	mrs x20,mpidr_el1
	and x20,x20,#0xff
	mrs x9,cntfrq_el0
	lsr x9,x9,#2                 // 250 ms per slot
	mul x9,x9,x20
	mrs x10,cntvct_el0
	add x10,x10,x9
2:	mrs x11,cntvct_el0
	cmp x11,x10
	b.lo 2b
	movz x12,#0x6000
	mov w13,#'\n'
	str w13,[x12]
	mov w13,#'K'
	str w13,[x12]
	add w13,w20,#'0'
	str w13,[x12]
	mov w13,#'='
	str w13,[x12]
	mov x14,#60
3:	lsr x15,x19,x14
	and x15,x15,#0xf
	cmp x15,#10
	add x16,x15,#'0'
	add x17,x15,#('a'-10)
	csel x15,x16,x17,lo
	str w15,[x12]
	subs x14,x14,#4
	b.pl 3b
	mov w13,#'\n'
	str w13,[x12]
	cmp x20,#3
	b.ne 4f
	mrs x10,cntvct_el0
	add x10,x10,x9
5:	mrs x11,cntvct_el0
	cmp x11,x10
	b.lo 5b
	movz w0,#8
	movk w0,#0x8400,lsl #16      // PSCI SYSTEM_OFF
	hvc #0
4:	wfi
	b 4b
