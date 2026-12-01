# Native core of GF. The paper's runs used g++ 13.3 on Ubuntu 24.04.
CXX ?= g++
CXXFLAGS ?= -O3 -march=native -std=c++17

libgfcore.so: gfcore.cpp
	$(CXX) $(CXXFLAGS) -fPIC -shared -o $@ $<

clean:
	rm -f libgfcore.so
