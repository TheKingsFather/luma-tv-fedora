"""In-process libmpv engine and Qt OpenGL rendering. No player subprocess/window."""
import locale
import os
import sys
from pathlib import Path
import tempfile
import time
import mpv
from media_network import MediaRelay
from network import display
from urllib.parse import urlsplit
from PyQt6.QtCore import QObject,QTimer,pyqtSignal,Qt,QByteArray,QCoreApplication
from PyQt6.QtGui import QOpenGLContext,QSurfaceFormat

# The shared Qt context must match VideoSurface before QApplication starts.
if sys.platform == 'darwin':
    _format = QSurfaceFormat()
    _format.setVersion(4, 1)
    _format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    _format.setDepthBufferSize(24)
    _format.setStencilBufferSize(8)
    QSurfaceFormat.setDefaultFormat(_format)

from PyQt6.QtOpenGLWidgets import QOpenGLWidget

# Set before QApplication: Qt then preserves a QOpenGLWidget's native context
# when moving it between the main window and picture-in-picture host.
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

class Player(QObject):
    changed=pyqtSignal(float,float,bool)
    finished=pyqtSignal(bool)
    message=pyqtSignal(str)
    tracks_changed=pyqtSignal(object)
    quality_changed=pyqtSignal(str,str)
    buffering=pyqtSignal(bool)
    release_surface=pyqtSignal()
    media_reset=pyqtSignal()
    recording_changed=pyqtSignal(bool,str)
    recording_saved=pyqtSignal(str)
    recording_error=pyqtSignal(str)
    received=pyqtSignal(int,object)
    def __init__(self,parent=None):
        super().__init__(parent)
        self.engine=None;self.folder=None;self.generation=0
        self.relay=None;self.allow_http_video=False;self.speed=1.;self.picture_size='Fit'
        self.streams=[];self.index=0;self.position=self.duration=0.
        self.paused=False;self.resume=0.;self.loading=False;self.headless=False
        self.quality='';self.quality_detail=''
        self.ready=False;self.tracks=[];self.volume=100.;self.muted=False;self.cache_paused=False
        self.media_loaded=False;self.recording_path=None;self.recording_started=0.;self._record_token=0;self._record_future=None
        self.received.connect(self._receive)
        self.timer=QTimer(self);self.timer.setInterval(500);self.timer.timeout.connect(self.tick)

    def start(self,streams,index=0,resume=0):
        self.stop()
        locale.setlocale(locale.LC_NUMERIC,'C')
        self.streams=list(streams);self.index=index;self.resume=resume
        self.position=self.duration=0.;self.paused=False;self.loading=False
        self.folder=tempfile.TemporaryDirectory(prefix='luma-subtitles-')
        if self.engine is None:
            self.ready=self.headless
            options=dict(vo='null' if self.headless else 'libmpv',osc=False,input_default_bindings=False,
                         input_vo_keyboard=False,terminal=False,config=False,idle=True,keep_open=False,
                         hwdec='auto-safe',ytdl=False,network_timeout=15,cache=True,
                         load_scripts=False,autoload_files=False,sub_auto='no')
            if sys.platform=='darwin':
                # Avoid VideoToolbox zero-copy IOSurface range/color mismatches
                # and tone-map HDR/wide-gamut streams for the 8-bit SDR GL FBO.
                options.update(hwdec='auto-copy',target_prim='bt.709',target_trc='srgb',
                               tone_mapping='bt.2390',hdr_compute_peak='no')
            if self.headless:options['ao']='null'
            self.engine=mpv.MPV(**options)
            epoch=self.generation
            for name in ('time-pos','duration','pause','track-list','paused-for-cache','volume','mute','video-params'):
                self.engine.observe_property(name,lambda prop,value,e=epoch:self.received.emit(e,{'event':'property-change','name':prop,'data':value}))
            @self.engine.event_callback('file-loaded','end-file')
            def event(ev):
                if ev.event_id.value==mpv.MpvEventID.FILE_LOADED:
                    self.received.emit(epoch,{'event':'file-loaded'})
                elif ev.event_id.value==mpv.MpvEventID.END_FILE:
                    self.received.emit(epoch,{'event':'end-file','reason':ev.data.reason})
            self._event_handler=event
        self.deadline=time.monotonic()+35;self.timer.start()
        if self.ready:self.load()

    def surface_ready(self):
        if self.engine and not self.ready:
            self.ready=True
            QTimer.singleShot(0,self.load)

    def send(self,*command):
        if not self.engine:return
        if command[:1]==('set_property',) and command[1] in ('aid','vid','sid'):
            self.stop_recording()
        try:
            if command[0]=='set_property':self.engine[command[1]]=command[2]
            else:self.engine.command(*command)
        except (ValueError,RuntimeError,SystemError,mpv.ShutdownError):
            self.message.emit('That playback action is not available for this source.')

    def load(self):
        if not self.engine or not self.ready or not self.streams:return
        self.media_reset.emit()
        self.stop_recording();self.media_loaded=False;self.set_quality(None)
        stream=self.streams[self.index]
        self.close_relay()
        url=stream['url']
        if urlsplit(url).scheme in ('http','https'):
            try:
                self.relay=MediaRelay(stream,self.allow_http_video)
                url=self.relay.url
            except (OSError,ValueError):
                self.failover()
                return
        self.send('set_property','pause',False)
        self.set_speed(self.speed)
        self.set_picture_size(self.picture_size)
        self.send('loadfile',url,'replace')
        self.loading=True;self.deadline=time.monotonic()+35
        self.buffering.emit(True)
        self.message.emit('Opening '+display(stream.get('name',stream.get('provider','your source'))))

    def close_relay(self):
        if self.relay:
            self.relay.close()
            self.relay=None

    def set_speed(self, speed):
        self.speed=speed
        self.send('set_property','speed',speed)

    def set_picture_size(self, size):
        self.picture_size=size
        self.send('set_property','keepaspect',size!='Stretch')
        self.send('set_property','panscan',1. if size=='Fill' else 0.)

    def tick(self):
        if self.recording:self.recording_changed.emit(True,str(self.recording_path))
        if self.loading and time.monotonic()>self.deadline:self.failover()
        if not self.ready and time.monotonic()>self.deadline:
            self.timer.stop();self.message.emit('Could not initialize the embedded video renderer. Check your graphics driver.')

    def _receive(self,epoch,event):
        if event['event']=='recording-finished':
            if event['token']==self._record_token and self.recording:
                self._finish_recording(event['error'])
            return
        if epoch!=self.generation or self.engine is None or not self.streams:return
        if event['event']=='property-change':
            name,value=event['name'],event.get('data')
            if name=='time-pos' and isinstance(value,(int,float)):self.position=float(value)
            elif name=='duration' and isinstance(value,(int,float)):self.duration=float(value)
            elif name=='pause':self.paused=bool(value)
            elif name=='mute':self.muted=bool(value)
            elif name=='video-params':self.set_quality(value)
            elif name=='track-list':self.tracks=value or [];self.tracks_changed.emit(self.tracks)
            elif name=='paused-for-cache':self.cache_paused=bool(value);self.buffering.emit(self.cache_paused or self.loading)
            elif name=='volume' and isinstance(value,(int,float)):self.volume=float(value)
            self.changed.emit(self.position,self.duration,self.paused)
        elif event['event']=='file-loaded':
            self.loading=False;self.media_loaded=True
            if self.resume:self.seek(self.resume);self.resume=0
            self.buffering.emit(False);self.message.emit('Playing in Luma')
            self.recording_changed.emit(self.recording,str(self.recording_path or ''))
        elif event['event']=='end-file':
            self.media_loaded=False;self.stop_recording();self.set_quality(None)
            self.recording_changed.emit(False,'')
            if event['reason']==mpv.MpvEventEndFile.ERROR:self.failover()
            elif event['reason']==mpv.MpvEventEndFile.EOF:self.finished.emit(True)

    def set_quality(self,params):
        params=params if isinstance(params,dict) else {}
        width,height=params.get('w'),params.get('h')
        valid=all(isinstance(v,(int,float)) and not isinstance(v,bool) and v>0 for v in (width,height))
        quality=f'{int(height)}p' if valid else ''
        detail=f'{int(width)} × {int(height)} · Current video resolution' if valid else 'Video resolution unavailable'
        if (quality,detail)!=(self.quality,self.quality_detail):
            self.quality,self.quality_detail=quality,detail
            self.quality_changed.emit(quality,detail)

    def failover(self):
        self.loading=False
        if self.index+1<len(self.streams):
            self.index+=1;self.resume=self.position;self.load()
        else:
            self.buffering.emit(False);self.message.emit('No source could play. Choose another source from the title page.')

    @property
    def recording(self):return self.recording_path is not None

    @property
    def recording_elapsed(self):return max(0,time.monotonic()-self.recording_started) if self.recording else 0

    def start_recording(self,path):
        if self.recording:return False
        if not self.engine or not self.media_loaded or self.loading:
            self.recording_error.emit('Start playback before recording.');return False
        path=Path(path)
        if path.suffix.lower()!='.mkv':
            self.recording_error.emit('Choose a Matroska (.mkv) filename.');return False
        try:
            descriptor=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            os.close(descriptor)
        except FileExistsError:
            self.recording_error.emit('That filename already exists. Choose a new name to keep the original.');return False
        except OSError:
            self.recording_error.emit('Could not save there. Choose a writable folder with free space.');return False
        try:
            future=self.engine.command_async('dump-cache',self.position,'no',str(path))
        except (ValueError,RuntimeError,SystemError,mpv.ShutdownError):
            if path.exists() and not path.stat().st_size:path.unlink()
            self.recording_error.emit('This source could not start recording. Try another source.');return False
        self.recording_path=path;self.recording_started=time.monotonic();self._record_future=future
        self._record_token+=1;token=self._record_token
        self.recording_changed.emit(True,str(path))
        def completed(result):
            try:
                error=result.exception() is not None
                self.received.emit(self.generation,{'event':'recording-finished','token':token,'error':error})
            except RuntimeError:pass  # The owning Qt window has already closed.
        future.add_done_callback(completed)
        return self.recording

    def _finish_recording(self,error=False):
        path=self.recording_path
        if path is None:return
        self.recording_path=None;self._record_future=None;self._record_token+=1
        self.recording_changed.emit(False,'')
        try:
            if path.stat().st_size:
                self.recording_saved.emit(str(path))
                if error:self.recording_error.emit('Recording ended early. Your partial recording was kept.')
            else:
                path.unlink()
                self.recording_error.emit('No media was received for the recording. Try another source.')
        except OSError:
            self.recording_error.emit('The recording file could not be accessed. Check the destination folder.')

    def stop_recording(self):
        if not self.recording:return
        # Invalidate the async completion before closing the writer. The stop
        # command finalizes its container; playback and the GL surface continue.
        self._record_token+=1;failed=False
        try:
            self.engine.command('dump-cache',0,0,'')
        except (ValueError,RuntimeError,SystemError,mpv.ShutdownError):failed=True
        self._finish_recording(failed)

    def pause(self):self.send('cycle','pause')
    def seek(self,position):
        self.stop_recording();self.send('seek',max(0,position),'absolute')
    def stop(self):
        """Unload media while retaining the window's single native render context."""
        self.media_reset.emit()
        self.stop_recording();self.set_quality(None)
        self.timer.stop();self.streams=[];self.loading=False;self.tracks=[];self.media_loaded=False
        self.send('stop')
        self.close_relay()
        if self.folder:self.folder.cleanup();self.folder=None
        self.buffering.emit(False)

    def shutdown(self):
        """Dispose the render context before terminating libmpv at app close."""
        self.stop();self.generation+=1
        if self.engine:
            self.release_surface.emit()
            engine=self.engine;self.engine=None
            engine.terminate()
        self.ready=False

class VideoSurface(QOpenGLWidget):
    frame_ready=pyqtSignal()
    failure=pyqtSignal(str)
    def __init__(self,player,parent=None):
        super().__init__(parent)
        self.player=player;self.render_context=None;self.frames=0
        fmt=QSurfaceFormat();fmt.setVersion(*( (4,1) if sys.platform=='darwin' else (3,3) ));fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile);fmt.setSwapInterval(1);self.setFormat(fmt)
        self.frame_ready.connect(self._update_frame,Qt.ConnectionType.QueuedConnection)
        self.player.release_surface.connect(self.cleanup)
        self.setMinimumSize(240,135)
        self.setMouseTracking(True)

    def initializeGL(self):
        try:
            def get_address(_,name):
                context=QOpenGLContext.currentContext()
                return int(context.getProcAddress(QByteArray(name))) if context else 0
            self._get_address=mpv.MpvGlGetProcAddressFn(get_address)
            self.render_context=mpv.MpvRenderContext(self.player.engine,'opengl',opengl_init_params={'get_proc_address':self._get_address})
            self.render_context.update_cb=self.frame_ready.emit
            self.context().aboutToBeDestroyed.connect(self.cleanup)
            self.player.surface_ready()
        except Exception:
            self.failure.emit('The embedded renderer could not initialize. Check your OpenGL driver.')

    def _update_frame(self):
        if self.render_context:
            self.render_context.update()
            self.update()

    def paintGL(self):
        if self.render_context:
            ratio=self.devicePixelRatioF()
            self.render_context.render(flip_y=True,opengl_fbo={'fbo':int(self.defaultFramebufferObject()),'w':round(self.width()*ratio),'h':round(self.height()*ratio),'internal_format':0})
            self.frames+=1

    def cleanup(self):
        if self.render_context:
            self.makeCurrent()
            self.render_context.update_cb=None
            self.render_context.free();self.render_context=None
            self.doneCurrent()
