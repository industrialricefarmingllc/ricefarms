CXX ?= g++
CXXFLAGS = -fPIC -g -O2 -std=c++23
LDFLAGS = -shared
INCLUDES = $(shell pkg-config --cflags hyprland)
LIBS = $(shell pkg-config --libs hyprland)

TARGET = lucid-overlay.so
SOURCES = src/main.cpp src/BlendPass.cpp
HEADERS = src/BlendPass.hpp
OBJ = $(SOURCES:.cpp=.o)

all: $(TARGET)

src/Shaders.hpp: shaders/glass.vert shaders/blend.frag embed.py
	python3 embed.py

%.o: %.cpp src/Shaders.hpp $(HEADERS)
	@echo "[$(CXX)] $<"
	@$(CXX) -c $(CXXFLAGS) $(INCLUDES) $< -o $@

$(TARGET): $(OBJ)
	@echo "Linking $(TARGET)..."
	@$(CXX) $(LDFLAGS) $(OBJ) -o $@ $(LIBS)

clean:
	rm -f $(OBJ) $(TARGET) src/Shaders.hpp

.PHONY: all clean
