package au.com.eieng.minutes;

import android.os.Handler;
import android.os.Looper;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import android.view.WindowManager;
import androidx.annotation.NonNull;
import io.flutter.embedding.android.FlutterActivity;
import io.flutter.embedding.engine.FlutterEngine;
import io.flutter.plugin.common.MethodChannel;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Android bridge. No network I/O on Flutter/UI thread, no token persistence, no logging.
 *  Stage 3 Grok Rev A adds "seal"/"unseal": AES-256-GCM with a non-exportable Android Keystore
 *  key for the local note queue (format "k1:" + base64(iv12 || ciphertext+tag)). */
public class MainActivity extends FlutterActivity {
    private static final String KEY_ALIAS = "eie_minutes_queue_v1";
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private final ExecutorService crypto=Executors.newSingleThreadExecutor();
    private final ExecutorService audio=Executors.newSingleThreadExecutor();
    private final Handler main=new Handler(Looper.getMainLooper());
    @Override public void configureFlutterEngine(@NonNull FlutterEngine engine){
        super.configureFlutterEngine(engine);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        new MethodChannel(engine.getDartExecutor().getBinaryMessenger(),"au.com.eieng/minutes").setMethodCallHandler((call,result)->{
            if("seal".equals(call.method)||"unseal".equals(call.method)){
                final boolean seal="seal".equals(call.method);final String arg=call.argument(seal?"plain":"sealed");
                if(arg==null){result.error("INVALID_ARGUMENT","Missing value",null);return;}
                try{crypto.execute(()->{
                    try{final String out=seal?seal(arg):unseal(arg);main.post(()->result.success(out));}
                    catch(Exception e){main.post(()->result.error(seal?"SEAL_FAILED":"UNSEAL_FAILED","Local storage protection failed",null));}
                });}catch(java.util.concurrent.RejectedExecutionException e){result.error("CLOSED","Closed",null);}
                return;
            }
            if(AudioBridge.handles(call.method)){AudioBridge.handle(this,call,result,audio,main);return;}
            if(!"request".equals(call.method)){result.notImplemented();return;}
            final String host=call.argument("host"), pin=call.argument("pin"), method=call.argument("method"), path=call.argument("path"), token=call.argument("token"),body=call.argument("body");final Integer port=call.argument("port");
            if(port==null){result.error("INVALID_ENDPOINT","Invalid endpoint",null);return;}
            try{io.execute(()->{
                try{PinnedTransport.Reply r=PinnedTransport.request(host,port,pin,method,path,token,body);Map<String,Object> out=new HashMap<>();out.put("status",r.status);out.put("body",r.body);main.post(()->result.success(out));}
                catch(Exception e){final String code=PinnedTransport.failureCode(e);main.post(()->result.error(code,"Secure link failed; local notes retained. Check PC, QR, certificate and network.",null));}
            });}catch(java.util.concurrent.RejectedExecutionException e){result.error("LINK_UNAVAILABLE","Link closed",null);}
        });
    }
    static SecretKey key() throws Exception {
        KeyStore ks=KeyStore.getInstance("AndroidKeyStore");ks.load(null);
        if(ks.containsAlias(KEY_ALIAS))return ((KeyStore.SecretKeyEntry)ks.getEntry(KEY_ALIAS,null)).getSecretKey();
        KeyGenerator g=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");
        g.init(new KeyGenParameterSpec.Builder(KEY_ALIAS,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256).setRandomizedEncryptionRequired(true).build());
        return g.generateKey();
    }
    static String seal(String plain) throws Exception {
        Cipher c=Cipher.getInstance("AES/GCM/NoPadding");c.init(Cipher.ENCRYPT_MODE,key());
        byte[] iv=c.getIV();byte[] ct=c.doFinal(plain.getBytes(StandardCharsets.UTF_8));
        if(iv.length!=12)throw new IllegalStateException("IV");
        byte[] all=new byte[iv.length+ct.length];System.arraycopy(iv,0,all,0,iv.length);System.arraycopy(ct,0,all,iv.length,ct.length);
        return "k1:"+Base64.encodeToString(all,Base64.NO_WRAP);
    }
    static String unseal(String sealed) throws Exception {
        if(!sealed.startsWith("k1:"))throw new IllegalArgumentException("FORMAT");
        byte[] all=Base64.decode(sealed.substring(3),Base64.NO_WRAP);if(all.length<12+16)throw new IllegalArgumentException("SHORT");
        Cipher c=Cipher.getInstance("AES/GCM/NoPadding");c.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,all,0,12));
        return new String(c.doFinal(all,12,all.length-12),StandardCharsets.UTF_8);
    }
    @Override public void onRequestPermissionsResult(int code,@NonNull String[] permissions,@NonNull int[] grants){super.onRequestPermissionsResult(code,permissions,grants);AudioBridge.onPermissionResult(this,code);}
    @Override protected void onDestroy(){io.shutdownNow();crypto.shutdownNow();audio.shutdownNow();super.onDestroy();}
}
