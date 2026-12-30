FROM python:3.13-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini tmux nano vim-tiny less tree procps file \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 1000 --create-home --shell /bin/bash student
COPY common/lab-start /usr/local/bin/lab-start
COPY common/tmux.conf /etc/lab-tmux.conf
COPY common/bashrc /opt/starter/.bashrc
COPY python/ /opt/starter/
USER 1000
WORKDIR /home/student
ENTRYPOINT ["tini", "--", "lab-start"]
