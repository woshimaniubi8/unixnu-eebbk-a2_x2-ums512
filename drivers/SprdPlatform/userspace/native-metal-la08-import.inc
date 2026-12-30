/* SPDX-License-Identifier: MIT */
/* Import qualification only: no command buffer, copy, shader or CPU fallback. */
#include <IOSurface/IOSurfaceRef.h>
enum { NmLA08Width=900, NmLA08Height=150, NmLA08BytesPerElement=2 };
static const uint32_t NmLA08PixelFormat=0x4c413038; /* 'LA08', as observed. */
static int surfaceLA08ImportQualification(id<MTLDevice> device,
    void (*counters)(uint64_t *,uint64_t *))
{
    static const size_t strides[]={1824,1856,1792};
    unsigned failures=0,unsupported=0;
    for(unsigned index=0;index<sizeof(strides)/sizeof(strides[0]);index++){
        /* Hold allocation constant so only row pitch varies across fixtures. */
        const size_t stride=strides[index],requestedBytes=327680;
        const int valid=stride>=NmLA08Width*NmLA08BytesPerElement;
        NSDictionary *properties=@{(__bridge id)kIOSurfaceWidth:@(NmLA08Width),
            (__bridge id)kIOSurfaceHeight:@(NmLA08Height),
            (__bridge id)kIOSurfaceBytesPerElement:@(NmLA08BytesPerElement),
            (__bridge id)kIOSurfaceBytesPerRow:@(stride),
            (__bridge id)kIOSurfacePixelFormat:@(NmLA08PixelFormat),
            (__bridge id)kIOSurfaceAllocSize:@(requestedBytes)};
        IOSurfaceRef surface=IOSurfaceCreate((__bridge CFDictionaryRef)properties);
        printf("nm la08-import: case=%u requested=900x150 format=LA08 bpe=2 stride=%zu bytes=%zu created=%d\n",
            index,stride,requestedBytes,surface?1:0);
        if(!surface){
            if(valid){failures++;fprintf(stderr,"nm la08-import: valid surface creation failed case=%u\n",index);}
            else printf("nm la08-import: negative rejected_at=IOSurfaceCreate\n");
            continue;
        }
        const size_t width=IOSurfaceGetWidth(surface),height=IOSurfaceGetHeight(surface);
        const size_t actualStride=IOSurfaceGetBytesPerRow(surface),bytes=IOSurfaceGetAllocSize(surface);
        const size_t bpe=IOSurfaceGetBytesPerElement(surface),planes=IOSurfaceGetPlaneCount(surface);
        const uint32_t format=IOSurfaceGetPixelFormat(surface);
        const void *base=IOSurfaceGetBaseAddress(surface);
        printf("nm la08-import: case=%u actual=%zux%zu format=%08x bpe=%zu stride=%zu bytes=%zu planes=%zu base=%p id=%u\n",
            index,width,height,format,bpe,actualStride,bytes,planes,base,IOSurfaceGetID(surface));
        printf("nm la08-import: case=%u plane0=%zux%zu bpe=%zu stride=%zu base=%p\n",index,
            IOSurfaceGetWidthOfPlane(surface,0),IOSurfaceGetHeightOfPlane(surface,0),
            IOSurfaceGetBytesPerElementOfPlane(surface,0),IOSurfaceGetBytesPerRowOfPlane(surface,0),
            IOSurfaceGetBaseAddressOfPlane(surface,0));
        /* Root-only test. Do not silently switch to a normalized or planar case.
         * The allocator may round allocation up, never below the request. */
        if(width!=NmLA08Width || height!=NmLA08Height || format!=NmLA08PixelFormat ||
            bpe!=NmLA08BytesPerElement || actualStride!=stride || planes!=0 ||
            bytes<requestedBytes || !base){
            failures++;CFRelease(surface);
            fprintf(stderr,"nm la08-import: case=%u requested layout not reproduced; import not attempted\n",index);
            continue;
        }
        MTLTextureDescriptor *td=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRG8Unorm
            width:NmLA08Width height:NmLA08Height mipmapped:NO];
        td.storageMode=MTLStorageModeShared;td.usage=MTLTextureUsageShaderRead;
        uint64_t calls0[64]={0},calls1[64]={0},jobs0=0,jobs1=0;
        counters(calls0,&jobs0);
        id<MTLTexture> texture=[device newTextureWithDescriptor:td iosurface:surface plane:0];
        counters(calls1,&jobs1);
        printf("nm la08-import: case=%u texture=%d import_calls=%llu->%llu jobs=%llu->%llu\n",index,texture?1:0,
            (unsigned long long)calls0[NmVivaImportSurface],(unsigned long long)calls1[NmVivaImportSurface],
            (unsigned long long)jobs0,(unsigned long long)jobs1);
        if(jobs1!=jobs0){failures++;fprintf(stderr,"nm la08-import: unexpected GPU jobs in import-only test\n");}
        if(!valid){
            if(texture){failures++;fprintf(stderr,"nm la08-import: undersized stride incorrectly accepted\n");}
        }else if(!texture){
            if(stride==1824){unsupported++;fprintf(stderr,"nm la08-import: observed rejection stride=1824; consult driver stderr for cause\n");}
            else{failures++;fprintf(stderr,"nm la08-import: aligned positive control rejected\n");}
        }else if(texture.width!=NmLA08Width || texture.height!=NmLA08Height ||
            texture.pixelFormat!=MTLPixelFormatRG8Unorm || texture.textureType!=MTLTextureType2D ||
            !texture.iosurface || IOSurfaceGetID(texture.iosurface)!=IOSurfaceGetID(surface) || texture.iosurfacePlane!=0){
            failures++;fprintf(stderr,"nm la08-import: returned texture metadata mismatch\n");
        }
        texture=nil;CFRelease(surface);
    }
    printf("nm la08-import: RESULT failures=%u unsupported=%u pixels_tested=0 GPU_work_requested=0\n",failures,unsupported);
    /* Known unsupported input remains nonzero; never advertise it as a pass. */
    return failures?65:unsupported?42:0;
}
