{
  description = "Voice LLM - Voice to LLM interface";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs {
          inherit system;
          config.allowUnfree = true;
        };
        pythonEnv = pkgs.python3.withPackages (ps: with ps; [
          wxpython
          faster-whisper
          pyaudio
          openai
          numpy
        ]);
        
        libPath = pkgs.lib.makeLibraryPath [
          pkgs.stdenv.cc.cc
          pkgs.portaudio
          pkgs.cudaPackages.cudatoolkit
          pkgs.cudaPackages.cudnn
          pkgs.libGL
          pkgs.libx11
        ];

        voice-llm = pkgs.stdenv.mkDerivation {
          pname = "voice-llm";
          version = "0.1.0";
          src = ./.;

          nativeBuildInputs = [ pkgs.makeWrapper ];
          buildInputs = [ pythonEnv ];

          installPhase = ''
            mkdir -p $out/bin $out/share/voice-llm
            cp main.py $out/share/voice-llm/
            cp config.json prompt.md *.png $out/share/voice-llm/
            
            makeWrapper ${pythonEnv}/bin/python $out/bin/voice-llm \
              --add-flags "$out/share/voice-llm/main.py" \
              --prefix LD_LIBRARY_PATH : "${libPath}"
          '';

          meta = with pkgs.lib; {
            description = "A small wxPython GUI project with faster-whisper and LLM integration";
            license = licenses.mit; # Assuming MIT, adjust if needed
            platforms = platforms.linux;
          };
        };
      in
      {
        packages.default = voice-llm;
        
        apps.default = {
          type = "app";
          program = "${voice-llm}/bin/voice-llm";
        };

        devShells.default = pkgs.mkShell {
          buildInputs = [
            pythonEnv
            pkgs.portaudio
            pkgs.cudaPackages.cudatoolkit
            pkgs.cudaPackages.cudnn
          ];

          shellHook = ''
            export LD_LIBRARY_PATH=${libPath}:$LD_LIBRARY_PATH
            echo "Voice LLM environment loaded with GPU support"
            echo "Run 'python main.py' or 'nix run' to start"
          '';
        };
      }
    );
}
