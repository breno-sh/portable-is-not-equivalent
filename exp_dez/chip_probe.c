// Which silicon is under an n2? CPUID can be masked by the hypervisor; execution and timing cannot.
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <signal.h>
#include <setjmp.h>
#include <time.h>
#include <sched.h>
static sigjmp_buf jb; static void ill(int s){siglongjmp(jb,1);}
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1e9+t.tv_nsec;}
#define TRY(name,code) do{int ok=0; if(!sigsetjmp(jb,1)){code; ok=1;} printf("\"%s\":%d,",name,ok);}while(0)
// 1-cycle dependent adds: real core clock
static double ghz(void){double b=0;for(int r=0;r<7;r++){uint64_t n=20000000,x=1;double t=now();
 asm volatile("1:\n .rept 20\n add %%rcx,%0\n .endr\n dec %1\n jnz 1b\n":"+r"(x),"+r"(n)::"rcx","cc");
 double g=20000000.0*20/(now()-t); if(g>b)b=g;}return b;}
static double div64(void){double b=1e9;for(int r=0;r<7;r++){uint64_t n=5000000,a=0x7234567812345678ULL,d=3;double t=now();
 for(uint64_t i=0;i<n;i++){uint64_t q=a,m=0;asm volatile("divq %2":"+a"(q),"+d"(m):"r"(d):"cc"); a=q|0x7000000000000000ULL;}
 double v=(now()-t)/n;if(v<b)b=v;}return b;}
static double chase(size_t kb){size_t n=kb*1024/64;char*m;if(posix_memalign((void**)&m,2097152,4194304))return -1;memset(m,0,4194304);
 size_t*p=malloc(n*sizeof*p);for(size_t i=0;i<n;i++)p[i]=i;srand(7);for(size_t i=n-1;i>0;i--){size_t j=rand()%i,t=p[i];p[i]=p[j];p[j]=t;}
 for(size_t i=0;i<n;i++)*(void**)(m+i*64)=m+p[i]*64;
 double b=1e9;void**q=(void**)m;for(int r=0;r<9;r++){long k=4000000;double t=now();for(long i=0;i<k;i++){q=*(void***)q;asm volatile("":"+r"(q));}
 double v=(now()-t)/k;if(v<b)b=v;}free(p);free(m);return b;}
int main(void){cpu_set_t s;CPU_ZERO(&s);CPU_SET(0,&s);sched_setaffinity(0,sizeof s,&s);
 struct sigaction sa={0};sa.sa_handler=ill;sa.sa_flags=SA_NODEFER;sigaction(SIGILL,&sa,0);
 printf("{");
 TRY("avx512_vnni",asm volatile("vpdpbusd %%zmm1,%%zmm2,%%zmm3":::"xmm3"));      // both chips: positive control
 TRY("sha_ni",asm volatile("sha256msg1 %%xmm1,%%xmm0":::"xmm0"));                 // Ice Lake only
 TRY("gfni",asm volatile("gf2p8mulb %%xmm1,%%xmm0":::"xmm0"));                    // Ice Lake only
 TRY("avx512_vbmi",asm volatile("vpermb %%zmm1,%%zmm2,%%zmm3":::"xmm3"));         // Ice Lake only
 TRY("avx512_vpopcntdq",asm volatile("vpopcntq %%zmm1,%%zmm3":::"xmm3"));         // Ice Lake only
 TRY("amx_tilerelease",asm volatile(".byte 0xc4,0xe2,0x78,0x49,0xc0"));           // neither: negative control
 double g=ghz(),d=div64();printf("\"ghz\":%.3f,\"div64_ns\":%.2f,\"div64_cycles\":%.1f,\"chase_cycles\":{",g,d,d*g);
 int k[]={16,24,32,36,40,44,48,56,64,96,512,1024,1152,1280,1536,2048};int n=sizeof k/sizeof*k;
 for(int i=0;i<n;i++)printf("\"%d\":%.2f%s",k[i],chase(k[i])*g,i<n-1?",":"");
 printf("}}\n");return 0;}
