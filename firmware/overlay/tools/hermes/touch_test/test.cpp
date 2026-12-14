#include "stubs.hpp"
#define private public
#include "hermes_touch.h"
#undef private
int main(){
 HermesTouch s;
 using E=HermesTouch::Event;
 using R=HermesTouch::Report;
 using T=HermesTouch::Tap;
 assert(s.Connect());
 online=false;
 assert(!s.Connect());
 R report;
 auto next=[&](bytes status,bytes payload=bytes{}){
    tx.clear(); rx.clear();report={};
    rx.push_back(status);
    if(!payload.empty()){
       rx.push_back(payload);rx.push_back({0,0,0,0,0,0x82,0,0});
    }
    return s.ReadReport(report);
 };
 assert(next({0,0x40,0,0}));
 assert(tx==std::deque<bytes>({{32,0},{2,0,1,0},{4,0,1,0}}));
 assert(next({0,0x20,0,0}));
 assert(tx==std::deque<bytes>({{32,0},{80,0,0,0},{70,0,0,0},{2,0,1,0}}));
 assert(next({1,8,10,0},{0,0,0,0,1,50,20,0x11,80,0}));
 assert(report.event==E::Point&&report.x==306&&report.y==276&&report.id==1);
 assert(tx==std::deque<bytes>({{32,0},{0,3},{252,2},{2,0,1,0}}));
 T t;R pt=report;
 assert(!t.Feed(report,10));
 assert(!t.Feed({},20));
 assert(next({1,8,10,0},{0,0,0,0,1,50,20,0x11,0,0}));
 assert(report.event==E::Up && t.Feed(report,50));
 assert(!t.Feed(report,51));
 assert(!t.Feed(pt,200)&&!t.Feed(report,250));
 assert(!t.Feed(pt,1000)&&!t.Feed(report,1800));
 assert(!t.Feed(pt,2000)&&!t.Feed({E::Point,240,260,1},2030)&&!t.Feed(report,2100));
 assert(!t.Feed(pt,3000)&&!t.Feed({E::Point,310,276,2},3030)&&!t.Feed(report,3100));
 assert(!t.Feed(pt,4000)&&!t.Feed({E::Cancel},4050)&&!t.Feed(report,4100));
 assert(!t.Feed(pt,5000)&&!t.Feed(report,5001));
 assert(next({0,8,0,0})&&report.event==E::Up);
 assert(!t.Feed(pt,6000)&&t.Feed(report,6100));
 assert(next({1,8,16,0},bytes(16,0))&&report.event==E::Cancel);
 assert(next({1,8,10,0},{0,0,0,0,1,0,0,0x22,21,0})&&report.event==E::Cancel);
 assert(!next({1,8,4,0})&&!next({1,8,65,0})&&!next({1,8,255,255}));
 tx.clear();rx={{1,8,10,0},bytes(10,0)};
 for(int i=0;i<6;i++){rx.push_back({0,0,40,0,0,0,0,0});rx.emplace_back(40,0);}
 assert(!s.ReadReport(report)&&rx.size()==4);
 assert(s.Begin([](){}));assert(!s.Begin([](){}));
 puts("host checks passed (fake I2C + gesture timelines)");
}
