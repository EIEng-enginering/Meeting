package au.com.eieng.minutes;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.cert.*;
import java.util.*;
import javax.net.ssl.*;

/** Bounded local phone-link HTTP/1.0 client. Same source compiled by the JVM tests.
 * No redirect, proxy, platform trust fallback, plaintext or logging. Exact leaf pin
 * obtained from a trusted PC QR, verified before sending HTTP/credentials. */
public final class PinnedTransport {
    private PinnedTransport() {}
    public static final int MAX_BODY=16384, MAX_RESPONSE=262144, MAX_AUDIO_BODY=2*1024*1024;
    static final String UUID_RE="[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
    /** Stage 4.3: the chunk upload route. The query is fully constrained so nothing but numbers, a uuid and a hash can follow the path. */
    static boolean audioPath(String path){return path!=null&&path.matches("/audio\\?session_id="+UUID_RE+"&seq=[0-9]{1,4}&start_offset_ms=[0-9]{1,16}&duration_ms=[0-9]{1,5}&sha256=[0-9a-f]{64}");}
    public static final class Reply {
        public final int status; public final String body;
        Reply(int s,String b) { status=s; body=b; }
    }
    static boolean privateIpv4(String host) {
        if(host==null || !host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}"))return false;
        String[] a=host.split("\\.");int[] p=new int[4];
        for(int i=0;i<4;i++) { p[i]=Integer.parseInt(a[i]); if(p[i]>255 || !a[i].equals(Integer.toString(p[i])))return false; }
        return p[3]!=255 && (p[0]==127 || p[0]==10 || (p[0]==172 && p[1]>=16 && p[1]<=31) || (p[0]==192 && p[1]==168));
    }
    static byte[] parsePin(String s) throws IOException {
        if(s==null || !s.matches("[0-9a-f]{64}"))throw new IOException("INVALID_PIN");
        byte[] bytes=new byte[32];for(int i=0;i<32;i++)bytes[i]=(byte)Integer.parseInt(s.substring(i*2,i*2+2),16);return bytes;
    }
    static void verify(X509Certificate cert,byte[] pin) throws CertificateException {
        boolean same;
        try { cert.checkValidity(); same=MessageDigest.isEqual(MessageDigest.getInstance("SHA-256").digest(cert.getEncoded()),pin); }
        catch(GeneralSecurityException e){throw new CertificateException("CERTIFICATE_REFUSED");}
        if(!same)throw new CertificateException("PIN_MISMATCH");
    }
    /** D-24: a PC that answers with another certificate (every phone-link restart makes a new one) is told apart from a PC that cannot be
     *  reached, so that the person can be told to scan the new QR. Nothing has been sent to such a peer. */
    public static String failureCode(Exception e) { return "PIN_MISMATCH".equals(e.getMessage())?"PIN_MISMATCH":"LINK_UNAVAILABLE"; }
    private static String line(InputStream in) throws IOException {
        ByteArrayOutputStream out=new ByteArrayOutputStream();
        while(out.size()<4096){int c=in.read();if(c==-1)throw new EOFException("TRUNCATED_HEADERS");if(c=='\n'){byte[] a=out.toByteArray();if(a.length<1||a[a.length-1]!='\r')throw new IOException("BAD_HEADER_LINE");return new String(a,0,a.length-1,StandardCharsets.US_ASCII);}out.write(c);}
        throw new IOException("HEADER_LIMIT");
    }
    private static boolean allowed(String method,String path) {
        if("POST".equals(method))return "/pair".equals(path)||"/session".equals(path)||"/note".equals(path)||"/audio/gap".equals(path)||audioPath(path);
        if(!"GET".equals(method)||path==null)return false;
        return path.equals("/health") || path.matches("/(session|notes/status|audio/status)\\?session_id=[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");
    }
    public static Reply request(String host,int port,String pinHex,String method,String path,String token,String body) throws IOException,GeneralSecurityException {
        return request(host,port,pinHex,method,path,token,body==null?null:body.getBytes(StandardCharsets.UTF_8),"application/json");
    }
    /** Same pinned, bounded exchange with a binary body. Audio (audio/wav) is allowed only on the chunk route, JSON everywhere else. */
    public static Reply request(String host,int port,String pinHex,String method,String path,String token,byte[] payload,String contentType) throws IOException,GeneralSecurityException {
        if(!privateIpv4(host)||port<1||port>65535||!allowed(method,path))throw new IOException("INVALID_ENDPOINT");
        boolean audio=audioPath(path);
        if(!(audio?"audio/wav":"application/json").equals(contentType))throw new IOException("INVALID_CONTENT_TYPE");
        if(token!=null&&!token.matches("[A-Za-z0-9_-]{1,128}"))throw new IOException("INVALID_TOKEN");
        if(path.equals("/pair")&&token!=null || !path.equals("/pair")&&!path.equals("/health")&&token==null)throw new IOException("INVALID_AUTH_SCOPE");
        if(payload==null)payload=new byte[0];
        if(payload.length>(audio?MAX_AUDIO_BODY:MAX_BODY) || (method.equals("POST")&&payload.length==0) || (method.equals("GET")&&payload.length>0))throw new IOException("BODY_LIMIT");
        byte[] pin=parsePin(pinHex);
        final boolean[] otherCertificate={false};
        X509TrustManager manager=new X509TrustManager(){
            public X509Certificate[] getAcceptedIssuers(){return new X509Certificate[0];}
            public void checkClientTrusted(X509Certificate[] chain,String auth)throws CertificateException{throw new CertificateException("CLIENT_CERT_NOT_SUPPORTED");}
            public void checkServerTrusted(X509Certificate[] chain,String auth)throws CertificateException{if(chain==null||chain.length==0)throw new CertificateException("NO_CERTIFICATE");try{verify(chain[0],pin);}catch(CertificateException e){if("PIN_MISMATCH".equals(e.getMessage()))otherCertificate[0]=true;throw e;}}
        };
        SSLContext ctx=SSLContext.getInstance("TLS");ctx.init(null,new TrustManager[]{manager},new SecureRandom());
        // Close the socket at an absolute deadline even if a peer trickles bytes.
        try(Socket raw=new Socket(Proxy.NO_PROXY)){
            java.util.Timer timer=new java.util.Timer(true);
            timer.schedule(new TimerTask(){public void run(){try{raw.close();}catch(IOException ignored){}}},10000);
            try {
                raw.connect(new InetSocketAddress(InetAddress.getByAddress(parseIpv4(host)),port),3000);raw.setSoTimeout(5000);
                try(SSLSocket socket=(SSLSocket)ctx.getSocketFactory().createSocket(raw,host,port,true)){
                    List<String> supported=Arrays.asList(socket.getSupportedProtocols());List<String> tls=new ArrayList<>();if(supported.contains("TLSv1.3"))tls.add("TLSv1.3");if(supported.contains("TLSv1.2"))tls.add("TLSv1.2");if(tls.isEmpty())throw new IOException("TLS_UNAVAILABLE");socket.setEnabledProtocols(tls.toArray(new String[0]));socket.setSoTimeout(5000);
                    try{socket.startHandshake();}catch(IOException e){if(otherCertificate[0])throw new IOException("PIN_MISMATCH");throw e;}
                    verify((X509Certificate)socket.getSession().getPeerCertificates()[0],pin);
                    // NO request line, token or body has been sent until after this point.
                    OutputStream out=socket.getOutputStream();String headers=method+" "+path+" HTTP/1.0\r\nHost: "+host+":"+port+"\r\nConnection: close\r\nAccept: application/json\r\n";
                    if(token!=null)headers+="Authorization: Bearer "+token+"\r\n";
                    if(method.equals("POST"))headers+="Content-Type: "+contentType+"\r\nContent-Length: "+payload.length+"\r\n";
                    out.write((headers+"\r\n").getBytes(StandardCharsets.US_ASCII));out.write(payload);out.flush();
                    InputStream in=new BufferedInputStream(socket.getInputStream());String statusLine=line(in);if(!statusLine.matches("HTTP/1\\.[01] [1-5][0-9]{2}( .*)?"))throw new IOException("BAD_RESPONSE");int status=Integer.parseInt(statusLine.substring(9,12));
                    // Never follow redirects, even to the same IP.
                    if(status>=300&&status<400)throw new IOException("REDIRECT_REFUSED");
                    int length=-1,total=0;boolean json=false;
                    for(int i=0;i<50;i++) {String h=line(in);total+=h.length();if(total>16384)throw new IOException("HEADER_LIMIT");if(h.isEmpty())break;if(i==49)throw new IOException("HEADER_LIMIT");int colon=h.indexOf(':');if(colon<1)throw new IOException("BAD_HEADER");String k=h.substring(0,colon).toLowerCase(Locale.ROOT),v=h.substring(colon+1).trim();
                        if(k.equals("content-length")){if(length!=-1||!v.matches("[0-9]{1,7}"))throw new IOException("BAD_LENGTH");length=Integer.parseInt(v);}
                        else if(k.equals("transfer-encoding")||k.equals("content-encoding"))throw new IOException("UNSUPPORTED_ENCODING");
                        else if(k.equals("content-type")){if(json||!v.split(";",2)[0].trim().equalsIgnoreCase("application/json"))throw new IOException("JSON_REQUIRED");json=true;}
                    }
                    if(!json||length<1||length>MAX_RESPONSE)throw new IOException("RESPONSE_LIMIT_OR_TYPE");
                    byte[] result=new byte[length];new DataInputStream(in).readFully(result);
                    String decoded=StandardCharsets.UTF_8.newDecoder().onMalformedInput(java.nio.charset.CodingErrorAction.REPORT).onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT).decode(java.nio.ByteBuffer.wrap(result)).toString();
                    return new Reply(status,decoded);
                }
            } finally {timer.cancel();}
        }
    }
    private static byte[] parseIpv4(String host){String[] x=host.split("\\.");byte[] out=new byte[4];for(int i=0;i<4;i++)out[i]=(byte)Integer.parseInt(x[i]);return out;}
}
