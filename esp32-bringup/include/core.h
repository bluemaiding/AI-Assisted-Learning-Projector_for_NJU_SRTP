#pragma once
#include <cstdint>
#include <cstdio>
#include <cmath>
#include <initializer_list>

// Pure C++: the same implementation is compiled on the PC and the ESP32.
struct Deadline {
  uint64_t next=0, period=10000, missed=0, lateCalls=0, maxLate=0, totalLate=0;
  void start(uint32_t hz,uint64_t now) { period=1000000/hz; next=now+period; missed=lateCalls=maxLate=totalLate=0; }
  uint64_t due(uint64_t now) {
    if(now<next) return 0;
    const uint64_t late=now-next;
    if(late) { ++lateCalls;totalLate+=late;if(late>maxLate) maxLate=late; }
    const uint64_t slots=late/period+1;
    next+=slots*period; missed+=slots-1;
    return slots; // at most ONE sample is produced, even when slots > 1
  }
};
struct Point { int x,y,type; };
struct Generator {
  Point next(uint32_t index,uint32_t hz,bool drag) {
    if(!drag) {
      const uint32_t k=index%hz;
      return {512,384,k==0?2:(k==hz/2?3:(k<hz/2?1:0))};
    }
    const uint32_t n=2*hz,k=index%n;
    const double angle=6.283185307179586*k/(n-1);
    return {512+int(100*std::cos(angle)),384+int(100*std::sin(angle)),k==0?2:(k==n-1?3:1)};
  }
};
inline size_t eventLine(char* out,size_t cap,uint32_t run,uint32_t seq,uint64_t us,Point p) {
  const int n=std::snprintf(out,cap,"E,1,%08lx,%lu,%llu,%d,%d,%d,100\n",
      (unsigned long)run,(unsigned long)seq,(unsigned long long)us,p.x,p.y,p.type);
  return n>0 && size_t(n)<cap && n<=64 ? size_t(n):0;
}
