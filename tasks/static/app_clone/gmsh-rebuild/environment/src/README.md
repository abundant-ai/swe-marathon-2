`scripts/package.sh` copies `gmsh-gmsh_4_15_2.tar.gz` here: the GitLab tag archive of Gmsh 4.15.2
that the Dockerfile otherwise downloads, with the sha256 the Dockerfile checks. The archive is
not kept in git. Without it the image build downloads it from gitlab.onelab.info.
