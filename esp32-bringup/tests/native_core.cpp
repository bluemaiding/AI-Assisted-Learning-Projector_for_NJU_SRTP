#include "core.h"
#include <cassert>
#include <cstdio>
#include <cstring>
int main() {
  Deadline d; d.start(100, 1000);
  assert(d.due(10999)==0); assert(d.due(11000)==1);
  assert(d.due(46000)==3); assert(d.missed==2);
  assert(d.lateCalls==1 && d.maxLate==25000 && d.totalLate==25000);
  assert(d.due(46000)==0); // no burst catch-up
  for (int rate : {10,50,100}) {
    Generator g;
    for (int i=0;i<rate*5;i++) {
      auto e=g.next(i,rate,false);
      assert(e.x>=0 && e.x<1024 && e.y>=0 && e.y<768);
      if (i%rate==0) assert(e.type==2);
      if (i%rate==rate/2) assert(e.type==3);
    }
    auto down=g.next(0,rate,true); auto up=g.next(2*rate-1,rate,true);
    assert(down.type==2 && up.type==3);
  }
  char line[65]; auto n=eventLine(line,sizeof(line),0xffffffff,0xffffffff,
      18446744073709551615ULL,{1023,767,3});
  assert(n>0 && n<=64 && line[n-1]=='\n');
  assert(eventLine(line,8,1,1,1,{0,0,1})==0);
  std::puts("native core tests passed");
}
