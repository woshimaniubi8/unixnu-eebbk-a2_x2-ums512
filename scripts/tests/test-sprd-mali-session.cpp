/* Host test stub for kernel proc_selfname() diagnostic symbol. */
extern "C" const char *proc_selfname(void) { return "host-test"; }
// SPDX-License-Identifier: GPL-2.0-only
// Run actual BO/client/MMU/job code against powered register and allocation doubles.
#include "NativeMaliUserClient.h"
#include "NativeMaliJob.h"
#include "NativeMaliRegs.h"
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <vector>
#include <cstdio>
extern "C" void sprd_mali_trace_mark(unsigned,const char *) {}

class RegisterFile final : public NativeMaliRegisterTarget {
public:
    uint32_t data[0x4000/4]={};
    std::vector<unsigned> submitted;
    bool completeOnStart=true;
    bool stopOnCommand=true;
    bool clearErrorPointers=false;
    uint32_t failedRead=UINT32_MAX;
    void complete(unsigned js) {data[JOB_INT_RAWSTAT/4]|=JOB_INT_MASK_DONE(js);}
    IOReturn read32(uint32_t at,uint32_t *v) override {
        if(!v || at>=sizeof(data) || (at&3))return kIOReturnBadArgument;
        if(at==failedRead)return kIOReturnNotReady;
        *v=data[at/4];return kIOReturnSuccess;
    }
    IOReturn write32(uint32_t at,uint32_t v) override {
        if(at>=sizeof(data) || (at&3))return kIOReturnBadArgument;
        if(clearErrorPointers) {
            for(unsigned js=0;js<3;++js) {
                const uint32_t error=JOB_INT_MASK_ERR(js);
                const bool cancel=at==JS_COMMAND_NEXT(js) && v==JS_COMMAND_NOP;
                const bool ack=at==JOB_INT_CLEAR && (v & error);
                if((cancel || ack) && (data[JOB_INT_RAWSTAT/4] & error)) {
                    data[JS_HEAD_LO(js)/4]=data[JS_HEAD_HI(js)/4]=0;
                    data[JS_TAIL_LO(js)/4]=data[JS_TAIL_HI(js)/4]=0;
                }
            }
        }
        if(at==JOB_INT_CLEAR)data[JOB_INT_RAWSTAT/4]&=~v;
        else data[at/4]=v;
        for(unsigned js=0;js<3;++js)if(at==JS_COMMAND_NEXT(js) && v==JS_COMMAND_START) {
            submitted.push_back(js); data[at/4]=0;
            if(completeOnStart)complete(js);
        }
        for(unsigned js=0;js<3;++js)if(at==JS_COMMAND(js) && v==JS_COMMAND_HARD_STOP && stopOnCommand)
            data[JOB_INT_JS_STATE/4]&=~MK_JS_MASK(js);
        return kIOReturnSuccess;
    }
    IOReturn delay(uint64_t) override {return kIOReturnSuccess;}
};
class Pages final : public NativeMaliPageSource {
    uint64_t next_=0x20000000;
public:
    unsigned live=0;
    IOReturn alloc(NativeMaliPage *p) override {
        auto *cpu=std::aligned_alloc(4096,4096);
        if(!cpu)return kIOReturnNoMemory;
        *p={cpu,next_,4096};next_+=4096;++live;
        return kIOReturnSuccess;
    }
    void release(const NativeMaliPage &p) override {std::free(p.cpu);--live;}
};
class Buffers final : public NativeMaliMemorySource {
    uint64_t next_=0x30000000;
public:
    unsigned live=0;
    void *external=nullptr;
    uint64_t lastPhysical=0;
    unsigned imported=0,released=0;
    bool failImport=false,malformedImport=false;
    IOReturn importUser(uint64_t address,size_t bytes,void **cpu,
        NativeMaliMemorySpan *spans,size_t *count) override {
        if(failImport)return kIOReturnIOError;
        if(reinterpret_cast<void *>(address)!=external)return kIOReturnBadArgument;
        *cpu=external;spans[0]={0,0x38000000,bytes};
        if(malformedImport)spans[0].bytes-=4096;
        *count=1;++live;++imported;return kIOReturnSuccess;
    }
    IOReturn alloc(size_t bytes,void **cpu,NativeMaliMemorySpan *spans,size_t *count) override {
        *cpu=std::aligned_alloc(4096,bytes);
        if(!*cpu)return kIOReturnNoMemory;
        memset(*cpu,0,bytes);spans[0]={0,next_,bytes};lastPhysical=next_;next_+=bytes;
        *count=1;++live;return kIOReturnSuccess;
    }
    void release(void *cpu,const NativeMaliMemorySpan *,size_t) override {
        if(cpu==external)++released;else std::free(cpu);
        --live;
    }
};
class Cache final : public NativeMaliCacheMaintainer {
public:
    unsigned clean=0,invalidate=0;
    const void *watch=nullptr;
    unsigned watchClean=0,watchInvalidate=0;
    uint64_t lastInvalidateAddress=0;
    size_t lastInvalidateBytes=0;
    bool failNextInvalidate=false;
    IOReturn maintainPhysical(uint64_t physical,size_t bytes,NativeMaliCacheOperation op) override {
        if(op==NativeMaliCacheInvalidate) {
            lastInvalidateAddress=physical;
            lastInvalidateBytes=bytes;
        }
        return maintain(reinterpret_cast<void *>(physical),bytes,op);
    }
    IOReturn maintain(void *address,size_t,NativeMaliCacheOperation op) override {
        if(op==NativeMaliCacheClean) {
            ++clean;
            if(address==watch)++watchClean;
        }
        if(op==NativeMaliCacheInvalidate) {
            ++invalidate;
            if(address==watch)++watchInvalidate;
            if(failNextInvalidate) {
                failNextInvalidate=false;
                return kIOReturnIOError;
            }
        }
        return kIOReturnSuccess;
    }
};

static void physicalCacheRangeTests()
{
    class UnmappedAlias final : public NativeMaliMemorySource {
    public:
        unsigned live=0;
        IOReturn alloc(size_t bytes,void **cpu,NativeMaliMemorySpan *spans,size_t *count) override {
            assert(bytes==0x4000 && !live);
            // Deliberately not dereferenceable: synchronization must use the
            // prepared PA list, not touch a CPU alias just to prefault it.
            *cpu=reinterpret_cast<void *>(0x4000);
            spans[0]={0,0x3a000000,0x1000};
            spans[1]={0x1000,0x3b000000,0x1000};
            spans[2]={0x2000,0x3c000000,0x2000};
            *count=3;++live;return kIOReturnSuccess;
        }
        void release(void *cpu,const NativeMaliMemorySpan *,size_t count) override {
            assert(cpu==reinterpret_cast<void *>(0x4000) && live==1 && count==3);--live;
        }
    } source;
    class PhysicalCache final : public NativeMaliCacheMaintainer {
    public:
        struct Record {uint64_t address;size_t bytes;NativeMaliCacheOperation operation;};
        std::vector<Record> calls;
        unsigned fail=0;
        IOReturn maintain(void *,size_t,NativeMaliCacheOperation) override {
            std::abort(); // A return to virtual cache synchronization is a regression.
        }
        IOReturn maintainPhysical(uint64_t pa,size_t bytes,NativeMaliCacheOperation op) override {
            calls.push_back({pa,bytes,op});
            return calls.size()==fail?kIOReturnIOError:kIOReturnSuccess;
        }
    } cache;
    auto memory=std::make_unique<NativeMaliMemory>();
    assert(memory->prepare(&source,0x4000,false,&cache)==0);
    assert(memory->cleanForDevice(0x800,0x1800)==0 && cache.calls.size()==2);
    assert(cache.calls[0].address==0x3a000000 && cache.calls[0].bytes==0x1000);
    assert(cache.calls[1].address==0x3b000000 && cache.calls[1].bytes==0x1000);
    cache.calls.clear();
    assert(memory->cleanForDevice(0x1800,0x1000)==0 && cache.calls.size()==2);
    assert(cache.calls[0].address==0x3b000000 && cache.calls[0].bytes==0x1000);
    assert(cache.calls[1].address==0x3c000000 && cache.calls[1].bytes==0x1000);
    cache.calls.clear();
    assert(memory->invalidateForCpu(64,64)==kIOReturnBadArgument && cache.calls.empty());
    assert(memory->cleanForDevice(0x3fff,2)==kIOReturnBadArgument && cache.calls.empty());
    assert(memory->cleanForDevice(SIZE_MAX,2)==kIOReturnBadArgument && cache.calls.empty());
    assert(memory->invalidateForCpu(0,0x4000)==0 && cache.calls.size()==3);
    assert(cache.calls[2].address==0x3c000000 && cache.calls[2].bytes==0x2000);
    for(const auto &record:cache.calls)assert(record.operation==NativeMaliCacheInvalidate);
    cache.calls.clear();cache.fail=2;
    assert(memory->cleanForDevice(0,0x4000)==kIOReturnIOError && cache.calls.size()==2);
    assert(memory->prepared() && source.live==1);
    assert(memory->release()==0 && source.live==0);
    assert(memory->prepare(&source,0x4000,true,nullptr)==0);
    assert(memory->cleanForDevice(0,0x4000)==0 && memory->invalidateForCpu(0,0x4000)==0);
    assert(memory->release()==0 && source.live==0);
    class Unsupported final : public NativeMaliCacheMaintainer {
        IOReturn maintain(void *,size_t,NativeMaliCacheOperation) override {std::abort();}
    } unsupported;
    assert(memory->prepare(&source,0x4000,false,&unsupported)==0);
    assert(memory->cleanForDevice(0,0x4000)==kIOReturnUnsupported);
    assert(memory->release()==0 && source.live==0);
    puts("PASS: unmapped CPU alias, discontiguous PA cache ranges, partial clean rounding, whole-page invalidate and exact error propagation; no GPU execution asserted.");
}

int main() {
    physicalCacheRangeTests();
    RegisterFile regs;NativeMaliPower power;NativeMaliMmu mmu;NativeMaliGpuCore gpu;
    NativeMaliJobSlot jobs;Pages pages;Buffers buffers;Cache cache;
    assert(mmu.prepare(&regs,&power)==0 && mmu.setPresent(0xff)==0);
    assert(gpu.prepare(&regs,&power)==0);
    assert(jobs.prepare(&regs,&power,&mmu)==0 && jobs.setPresent(7,3)==0);
    NativeMaliGpuObservation obs{};obs.gpuId=0x74021000;obs.ias=48;obs.oas=40;
    auto a=std::make_unique<NativeMaliUserClient>();
    auto b=std::make_unique<NativeMaliUserClient>();
    NativeMaliVm va,vb;uint32_t aa=0,ab=0;
    assert(mmu.allocate(&aa)==0 && mmu.allocate(&ab)==0 && aa!=ab);
    assert(va.prepare(&pages,48,40,false,&cache)==0);
    assert(vb.prepare(&pages,48,40,false,&cache)==0);
    assert(mmu.enable(aa,va)==0 && mmu.enable(ab,vb)==0);
    assert(a->open(&buffers,&cache,false,&va,&mmu,aa,&jobs,&gpu,obs,1<<20)==0);
    assert(b->open(&buffers,&cache,false,&vb,&mmu,ab,&jobs,&gpu,obs,1<<20)==0);
    NativeMaliAbiParam param{0,0,0},paramReply{0,0,0};
    assert(a->dispatch(NativeMaliMethodGetParam,&param,sizeof(param),&paramReply,sizeof(paramReply))==0);
    assert(paramReply.parameter==0 && paramReply.value==0x7402);
    param.parameter=1;
    assert(a->getParam(param,&paramReply)==0 && paramReply.value==0x1000);
    param.parameter=13;
    assert(a->getParam(param,&paramReply)==0 && paramReply.value==obs.threadFeatures);
    param.parameter=41;paramReply.value=0xdead;
    assert(a->getParam(param,&paramReply)==kIOReturnUnsupported && paramReply.value==0xdead);
    param.parameter=0;param.reserved=1;
    assert(a->getParam(param,&paramReply)==kIOReturnBadArgument);
    NativeMaliAbiBoAlloc req{0x10000};NativeMaliAbiBoAllocReply bo{};
    assert(a->allocBo(req,&bo)==0);
    const uint64_t jobPhysical=buffers.lastPhysical;
    NativeMaliAbiBoMap map{bo.handle,0x1000000,3,0};NativeMaliAbiBoMapReply mapped{};
    assert(a->mapBo(map,&mapped)==0);
    assert(NativeMaliAbiValidate::boMap({bo.handle,0x1200000,7,0},0x10000)==0);
    assert(NativeMaliAbiValidate::boMap({bo.handle,0x1200000,11,0},0x10000)==kIOReturnUnsupported);
    const auto cleanBefore=cache.clean;
    NativeMaliAbiBoCacheSync sync{bo.handle,0,64,0,0};
    assert(a->dispatch(NativeMaliMethodBoCacheSync,&sync,sizeof(sync),nullptr,0)==0);
    assert(cache.clean==cleanBefore+1);
    assert(b->cacheSync(sync)==kIOReturnBadArgument);
    sync.offset=0xffff;sync.bytes=2;
    assert(a->cacheSync(sync)==kIOReturnBadArgument);
    sync.offset=0;sync.bytes=64;sync.type=2;
    assert(a->cacheSync(sync)==kIOReturnBadArgument);
    auto *memory=a->memoryForHandle(bo.handle);assert(memory && memory->mapped());
    auto *cpu=static_cast<uint8_t *>(memory->cpu());
    NativeMaliAbiBoAllocReply input{};
    assert(a->allocBo(req,&input)==0);
    assert(a->mapBo({input.handle,0x1100000,NativeMaliBoRead,0},&mapped)==0);
    cache.watch=reinterpret_cast<void *>(buffers.lastPhysical);
    NativeMaliAbiSubmit submit{0x1000000,0,0,0,0};NativeMaliAbiSubmitReply reply{};
    auto writeHeader=[&](unsigned type,uint64_t next=0) {
        NativeMaliJobHeader h;h.type=type;h.index=1;h.next=next;
        NativeMaliJobChain::packHeader(cpu,h);
    };
    writeHeader(NativeMaliJobFragment);
    assert(b->submit(submit,&reply)==kIOReturnBadArgument && regs.submitted.empty());
    assert(a->submit(submit,&reply)==0 && regs.submitted.back()==0);
    sync.type=0;
    assert(a->cacheSync(sync)==kIOReturnBusy);
    NativeMaliAbiBoFree free{bo.handle};
    assert(a->freeBo(free)==kIOReturnBusy);
    assert(a->submit(submit,&reply)==kIOReturnBusy);
    // Busy cleared the reply; the fence was the first JS0 submission.
    NativeMaliAbiWaitFence wait{NativeMaliAbiValidate::packFence(0,1),100000000};
    assert(b->waitFence(wait)==kIOReturnBadArgument);
    assert(a->waitFence(wait)==0 && cache.invalidate==1 && cache.watchClean==1 && cache.watchInvalidate==0);
    const NativeMaliAbiWaitFence first=wait;
    assert(a->waitFence(first)==0 && cache.invalidate==1);
    wait.timeout_ns=1000000001;
    assert(a->waitFence(wait)==kIOReturnBadArgument);
    writeHeader(NativeMaliJobWriteValue);
    regs.completeOnStart=false;
    assert(a->submit(submit,&reply)==0 && regs.submitted.back()==1);
    wait={reply.fence,0};
    assert(a->waitFence(wait)==kIOReturnTimeout && cache.invalidate==1);
    assert(a->waitFence(first)==0 && cache.invalidate==1 && jobs.outstanding(1));
    regs.complete(1);
    cache.failNextInvalidate=true;
    assert(a->waitFence(wait)==kIOReturnIOError && cache.invalidate==2 && !jobs.outstanding(1));
    assert(a->waitFence(first)==0 && cache.invalidate==2);
    assert(a->freeBo(free)==kIOReturnBusy && a->submit(submit,&reply)==kIOReturnBusy);
    assert(a->waitFence(wait)==0 && cache.invalidate==3);
    assert(a->waitFence(wait)==0 && cache.invalidate==3);
    regs.completeOnStart=true;
    writeHeader(NativeMaliJobCompute);
    assert(a->submit(submit,&reply)==0 && regs.submitted.back()==2);
    const uint64_t dependency=reply.fence;
    submit.wait_fence=dependency;
    // Submitting with a dependency reaps and synchronizes that fence once.
    assert(a->submit(submit,&reply)==0 && regs.submitted.back()==2 && cache.invalidate==4);
    assert(a->waitFence({dependency,0})==0 && cache.invalidate==4 && jobs.outstanding(2));
    wait={reply.fence,100000000};
    assert(a->waitFence(wait)==0 && cache.invalidate==5);
    assert(cache.watchClean==4 && cache.watchInvalidate==0);
    submit.wait_fence=0;
    const auto starts=regs.submitted.size();
    writeHeader(NativeMaliJobFragment,0x1000040);
    NativeMaliJobHeader next;next.type=NativeMaliJobCompute;next.index=2;
    NativeMaliJobChain::packHeader(cpu+64,next);
    assert(a->submit(submit,&reply)==kIOReturnBadArgument);
    writeHeader(NativeMaliJobFragment,0x1000000);
    assert(a->submit(submit,&reply)==kIOReturnBadArgument);
    writeHeader(127);
    assert(a->submit(submit,&reply)==kIOReturnUnsupported);
    submit.job_chain=0x100ffc0;writeHeader(NativeMaliJobFragment);
    assert(a->submit(submit,&reply)==kIOReturnUnsupported);
    submit.job_chain=0x1010000;
    assert(a->submit(submit,&reply)==kIOReturnBadArgument);
    assert(starts==regs.submitted.size());
    NativeMaliAbiQuery query{};query.abi_version=2;
    uint8_t output[sizeof(query)];memset(output,0x5a,sizeof(output));
    assert(a->dispatch(NativeMaliMethodQuery,&query,sizeof(query)-1,output,sizeof(output))==kIOReturnBadArgument);
    for(auto v:output)assert(v==0x5a);
    // A failed hardware completion cannot turn into success on a retry.
    submit.job_chain=0x1000000;
    writeHeader(NativeMaliJobTiler);
    assert(a->submit(submit,&reply)==0 && regs.submitted.back()==1);
    regs.clearErrorPointers=true;
    regs.data[JS_STATUS(1)/4]=0x58;
    regs.data[JS_HEAD_LO(1)/4]=0x1000000;
    regs.data[JS_HEAD_HI(1)/4]=0x2;
    regs.data[JS_TAIL_LO(1)/4]=0x1000100;
    regs.data[JS_TAIL_HI(1)/4]=0x3;
    regs.data[JOB_INT_RAWSTAT/4]|=JOB_INT_MASK_ERR(1)|JOB_INT_MASK_DONE(2);
    wait={reply.fence,0};
    NativeMaliJobCompletion fault{};
    assert(a->waitFence(wait,&fault)==kIOReturnIOError && cache.invalidate==5);
    assert(fault.exception()==0x58 && fault.isFault());
    assert(fault.jsHeadRead==kIOReturnSuccess && fault.jsHead==0x201000000ULL);
    assert(fault.jsTailRead==kIOReturnSuccess && fault.jsTail==0x301000100ULL);
    assert(fault.headWritebackRead==kIOReturnBadArgument);
    assert(regs.data[JOB_INT_RAWSTAT/4]==JOB_INT_MASK_DONE(2));
    assert(a->waitFence(wait)==kIOReturnIOError && cache.invalidate==5);
    NativeMaliAbiStatus status{};
    assert(a->status(&status)==0 && status.faults==1);

    NativeMaliFence unreadableHead{};
    assert(jobs.submit(0,0x1000000,aa,0,&unreadableHead)==kIOReturnSuccess);
    regs.data[JS_STATUS(0)/4]=0x58;
    regs.data[JS_HEAD_LO(0)/4]=0x1000000;
    regs.data[JS_TAIL_LO(0)/4]=0x2000000;
    regs.data[JOB_INT_RAWSTAT/4]|=JOB_INT_MASK_ERR(0);
    regs.failedRead=JS_HEAD_HI(0);
    assert(jobs.waitForCompletion(0,&fault,0)==kIOReturnIOError);
    assert(fault.jsHeadRead==kIOReturnNotReady && fault.jsHead==0);
    assert(fault.jsTailRead==kIOReturnSuccess && fault.jsTail==0x2000000);
    assert(jobs.faulted(0) && !jobs.outstanding(0));
    assert(regs.data[JOB_INT_RAWSTAT/4]==JOB_INT_MASK_DONE(2));
    regs.failedRead=UINT32_MAX;
    regs.data[JOB_INT_RAWSTAT/4]=0;
    puts("PASS: job error captures 64-bit slot pointers before ACK; diagnostic read failure preserves the error.");

    // Start a fresh test job on JS1. HEAD advances to job 2 on a different
    // page, so the writeback must come from that page, not the submitted head.
    assert(jobs.clearFault(1)==kIOReturnSuccess);
    regs.completeOnStart=false;
    writeHeader(NativeMaliJobTiler,0x1001040);
    next={}; next.type=NativeMaliJobIndexedVertex; next.index=2;
    NativeMaliJobChain::packHeader(cpu+0x1040,next);
    assert(a->submit(submit,&reply)==kIOReturnSuccess);
    wait={reply.fence,0};
    assert(a->waitFence(wait,&fault)==kIOReturnTimeout && cache.invalidate==5);
    next.exceptionStatus=0x58; next.firstIncompleteTask=13;
    next.faultPointer=0x1234567890ULL;
    NativeMaliJobChain::packHeader(cpu+0x1040,next);
    regs.data[JS_STATUS(1)/4]=0x58;
    regs.data[JS_HEAD_LO(1)/4]=0x1001040;
    regs.data[JOB_INT_RAWSTAT/4]=JOB_INT_MASK_ERR(1);
    assert(a->waitFence(wait,&fault)==kIOReturnIOError && cache.invalidate==6);
    assert(fault.headWritebackRead==kIOReturnSuccess);
    assert(fault.headJobType==NativeMaliJobIndexedVertex && fault.headJobIndex==2);
    assert(fault.headExceptionStatus==0x58 && fault.headFirstIncompleteTask==13);
    assert(fault.headFaultPointer==0x1234567890ULL);
    assert(cache.lastInvalidateAddress==jobPhysical+0x1000 && cache.lastInvalidateBytes==0x1000);
    assert(a->waitFence(wait,&fault)==kIOReturnIOError && cache.invalidate==6);
    assert(fault.headWritebackRead==kIOReturnNotReady);
    assert(jobs.clearFault(1)==kIOReturnSuccess);
    writeHeader(NativeMaliJobTiler);
    assert(a->submit(submit,&reply)==kIOReturnSuccess);
    regs.data[JS_STATUS(1)/4]=0x58;
    regs.data[JS_HEAD_LO(1)/4]=0x1000000;
    regs.data[JOB_INT_RAWSTAT/4]=JOB_INT_MASK_ERR(1);
    cache.failNextInvalidate=true;
    wait={reply.fence,0};
    assert(a->waitFence(wait,&fault)==kIOReturnIOError && cache.invalidate==7);
    assert(fault.headWritebackRead==kIOReturnIOError && !fault.headExceptionStatus);
    assert(fault.exception()==0x58 && jobs.faulted(1) && !jobs.outstanding(1));
    assert(a->waitFence(wait)==kIOReturnIOError && cache.invalidate==7);
    puts("PASS: error writeback samples the mapped hardware head page once and preserves the failed fence.");

    assert(a->freeBo(free)==0);
    assert(a->releaseAll()==0 && b->releaseAll()==0);

    // Imported storage aliases the caller's pages; no allocation or zeroing.
    assert(a->open(&buffers,&cache,false,&va,&mmu,aa,&jobs,&gpu,obs,1<<20)==0);
    assert(b->open(&buffers,&cache,false,&vb,&mmu,ab,&jobs,&gpu,obs,1<<20)==0);
    buffers.external=std::aligned_alloc(16384,16384);
    assert(buffers.external);memset(buffers.external,0x6b,16384);
    NativeMaliAbiBoImportUser imported{reinterpret_cast<uint64_t>(buffers.external),16384,0,0};
    NativeMaliAbiBoAllocReply left{},right{};
    const auto liveBefore=buffers.live;
    auto badImport=imported;badImport.address++;
    assert(a->importUser(badImport,&left)==kIOReturnBadArgument && !left.handle);
    badImport=imported;badImport.flags=1;
    assert(a->importUser(badImport,&left)==kIOReturnBadArgument);
    badImport=imported;badImport.address=UINT64_MAX-4095;
    assert(a->importUser(badImport,&left)==kIOReturnBadArgument);
    buffers.failImport=true;
    assert(a->importUser(imported,&left)==kIOReturnIOError && buffers.live==liveBefore);
    buffers.failImport=false;buffers.malformedImport=true;
    assert(a->importUser(imported,&left)==kIOReturnBadArgument && buffers.live==liveBefore);
    assert(buffers.released==1);buffers.malformedImport=false;
    assert(a->dispatch(NativeMaliMethodBoImportUser,&imported,sizeof(imported),&left,sizeof(left))==0);
    assert(b->importUser(imported,&right)==0 && a->hasImported() && b->hasImported());
    assert(a->memoryForHandle(left.handle)->cpu()==buffers.external);
    assert(b->memoryForHandle(right.handle)->cpu()==buffers.external);
    assert(static_cast<uint8_t *>(buffers.external)[0]==0x6b);
    NativeMaliAbiBoMap sharedMap{left.handle,0x1400000,3,0};
    assert(a->mapBo(sharedMap,&mapped)==kIOReturnBadArgument); // never executable
    sharedMap.permissions=7;assert(a->mapBo(sharedMap,&mapped)==0);
    assert(b->mapBo({right.handle,0x1800000,7,0},&mapped)==0);
    const auto invalidateBefore=cache.invalidate;
    assert(b->waitShared({right.handle})==0 && cache.invalidate==invalidateBefore+1);
    assert(b->waitShared({right.handle+1000})==kIOReturnBadArgument);
    assert(a->freeBo({left.handle})==0 && !a->hasImported());
    assert(buffers.released==2 && buffers.live==liveBefore+1);
    assert(b->freeBo({right.handle})==0 && !b->hasImported());
    assert(buffers.released==3 && buffers.live==liveBefore);
    assert(static_cast<uint8_t *>(buffers.external)[0]==0x6b);
    std::free(buffers.external);buffers.external=nullptr;
    assert(a->releaseAll()==0 && b->releaseAll()==0);
    puts("PASS: imported page aliasing, forced NOEXEC, bad-span/pin rollback, shared invalidation, balanced release.");

    NativeMaliFence present{};
    assert(jobs.submit(2,0x04000000,aa,0,&present)==0);
    regs.data[JOB_INT_JS_STATE/4]=MK_JS_MASK(2)|MK_JS_MASK(1);
    regs.data[JOB_INT_RAWSTAT/4]=JOB_INT_MASK_DONE(1);
    assert(jobs.abort({2,present.seqno+1})==kIOReturnBadArgument);
    assert(jobs.outstanding(2));
    regs.stopOnCommand=false;
    assert(jobs.abort(present)==kIOReturnTimeout && jobs.outstanding(2));
    regs.stopOnCommand=true;
    assert(jobs.abort(present)==0 && !jobs.outstanding(2) && jobs.faulted(2));
    assert(!jobs.fenceSignaled(present));
    assert(regs.data[JOB_INT_JS_STATE/4]==MK_JS_MASK(1));
    assert(regs.data[JOB_INT_RAWSTAT/4]==JOB_INT_MASK_DONE(1));
    assert(mmu.disable(aa)==0 && mmu.disable(ab)==0);
    assert(mmu.release(aa)==0 && mmu.release(ab)==0);
    va.reset();vb.reset();
    assert(buffers.live==0 && pages.live==0 && mmu.allocatedMask()==0);
    puts("PASS: per-AS routing, fence-bound DMA sync, read-only BOs, sticky faults and cleanup.");
    puts("PASS: timeout abort requires quiesced job slot and never frees a live DMA source.");
}
