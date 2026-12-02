# Mayor agent image, accept release: the previous release image plus a COPY-only layer that replaces the design brief, the two
# workspace tools and the start project's GameObserve plugin. The engine, OS and start project files are unchanged.
FROM 022499036267.dkr.ecr.us-east-1.amazonaws.com/unreal-engine/games/mayor-life-simulator/linux@sha256:e8d65ff7bf8997df550135842ef57e0c66b1103e02049d424d7c8fa7e5a98557
USER root
RUN rm -rf /workspace/inputs/assets/brief
COPY brief /workspace/inputs/assets/brief
RUN chown -R root:root /workspace/inputs/assets/brief && chmod -R a+rX,go-w /workspace/inputs/assets/brief && (! find /workspace/inputs -type l | grep .)
RUN rm -rf /workspace/inputs/assets/UEGame/Plugins/GameObserve /opt/library/UEGame/Plugins/GameObserve
COPY GameObserve /workspace/inputs/assets/UEGame/Plugins/GameObserve
COPY GameObserve /opt/library/UEGame/Plugins/GameObserve
COPY tools/ue-playtest tools/submit.sh /workspace/inputs/assets/tools/
COPY tools/ue-playtest tools/submit.sh /usr/local/bin/
RUN chown -R root:root /workspace/inputs /opt/library/UEGame /usr/local/bin/ue-playtest /usr/local/bin/submit.sh \
 && chmod -R a+rX,go-w /workspace/inputs /opt/library/UEGame \
 && chmod 755 /workspace/inputs/assets/tools/ue-playtest /workspace/inputs/assets/tools/submit.sh /usr/local/bin/ue-playtest /usr/local/bin/submit.sh
WORKDIR /workspace
