// Only Emby's ASF quick-preview command needs an explicit end frame.
// Build statically: Emby exports its own glibc to all child processes.
#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef EMBY_BIN
#define EMBY_BIN "/opt/emby-server/bin/"
#endif

static int preview(int argc, char **argv, const char **input) {
    int asf=0, image2=0, step=0;
    const char *out = strrchr(argv[argc-1], '/');
    if (!out || strcmp(out, "/img_%05d.jpg")) return 0;
    for (int i=1; i<argc-1; ++i) {
        const char *k=argv[i], *v=argv[i+1];
        if (!strncmp(k,"-frames",7) || !strcmp(k,"-vframes")) return 0;
        if (!strcmp(k,"-f")) {
            if (!*input && !strcmp(v,"asf")) asf=1;
            if (*input && !strcmp(v,"image2")) image2=1;
        } else if (!strcmp(k,"-i")) {
            if (*input || strncmp(v,"file:/",6)) return 0;
            *input=v;
        } else if (!strcmp(k,"-skip_interval")) {
            if (!v[0] || strlen(v)>5 || v[strspn(v,"0123456789")]) return 0;
            step=atoi(v);
        }
    }
    return asf && image2 && *input ? step : 0;
}

static int frame_limit(const char *input, int step) {
    struct stat st;
    if (stat(input+5,&st) || !S_ISREG(st.st_mode)) return 0;
    int fd[2];
    if (pipe(fd)) return 0;
    pid_t child=fork();
    if (child==0) {
        close(fd[0]);
        if (dup2(fd[1],STDOUT_FILENO)<0) _exit(127);
        if (fd[1]!=STDOUT_FILENO) close(fd[1]);
        signal(SIGALRM,SIG_DFL);
        alarm(10);
        execl(EMBY_BIN "ffprobe","ffprobe","-v","error","-protocol_whitelist","file",
            "-f","asf","-analyzeduration","1","-probesize","65536","-show_entries",
            "format=duration","-of","default=nw=1:nk=1",input,(char *)NULL);
        _exit(127);
    }
    close(fd[1]);
    if (child<0) { close(fd[0]); return 0; }
    FILE *stream=fdopen(fd[0],"r");
    char buf[96]={0};
    int ok=stream && fgets(buf,sizeof buf,stream) && feof(stream)==0 && strchr(buf,'\n') && fgetc(stream)==EOF;
    if (stream) fclose(stream); else close(fd[0]);
    int status=0;
    pid_t rc;
    do { rc=waitpid(child,&status,0); } while (rc<0 && errno==EINTR);
    if (!ok || rc!=child || !WIFEXITED(status) || WEXITSTATUS(status)) return 0;
    char *end=NULL;
    double duration=strtod(buf,&end);
    if (!end || strcmp(end,"\n") || !isfinite(duration) || duration<=0 || duration>864000) return 0;
    return (int)ceil(duration/step);
}

int main(int argc, char **argv) {
    if (argc<1) return 1;
    const char *input=NULL;
    int step=preview(argc,argv,&input);
    argv[0]=EMBY_BIN "ffmpeg";
    if (!step) execv(argv[0],argv);
    else {
        int limit=frame_limit(input,step);
        if (limit<=0) {
            fputs("Cannot safely bound ASF thumbnail extraction\n",stderr);
            return 1;
        }
        char frames[24];
        snprintf(frames,sizeof frames,"%d",limit);
        char **args=calloc((size_t)argc+3,sizeof *args);
        if (!args) return 1;
        memcpy(args,argv,sizeof *args*(argc-1));
        args[argc-1]="-frames:v";
        args[argc]=frames;
        args[argc+1]=argv[argc-1];
        execv(args[0],args);
    }
    perror("Emby FFmpeg");
    return 127;
}
